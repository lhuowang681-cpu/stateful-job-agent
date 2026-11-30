"""Same-source diagnostic comparison; fixture vectors are NOT real Dense quality.

Run from the repository: python -m scripts.compare_bm25_tokenization --output ...
Legacy tokenizer is the exact pre-change regex, only patched inside this process.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
from hashlib import sha256
import json
import io
from pathlib import Path
import re
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import NAMESPACE_URL, uuid5

from job_agent.knowledge import bm25_index
from job_agent.knowledge.career_benchmark import load_career_benchmark
from job_agent.knowledge.career_benchmark_compare import run_dense_bm25_comparison
from job_agent.knowledge.vector_index import InMemoryVectorIndex
from job_agent.knowledge.evaluation_contract import EvaluationDataset
from job_agent.resume_workspace.code_rag import CodeQuery, CodeRAGService
from job_agent.resume_workspace.evidence_reference import EvidenceReference
from job_agent.resume_workspace.long_term import LongTermRepository, ProjectCreate
from job_agent.resume_workspace.repository import SqliteResumeRepository

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests/fixtures/bm25_chinese/cases.json'


def legacy_tokenize(text):
    text = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', text)
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', text)
    return re.findall(r'[a-z0-9]+|[\u3400-\u4dbf\u4e00-\u9fff]', text.casefold())


class FixtureEmbedding:
    """Fixed word-count vectors, identical for both tokenizer variants."""
    terms = ('evaluator', 'rubric', '评分', '用户', '权限', 'response', '工具', '课程')

    def embed_query(self, text):
        lowered = text.casefold()
        return [0.1] + [float(lowered.count(term)) for term in self.terms]

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


class CareerFixtureEmbedding(FixtureEmbedding):
    # Same six features as the existing BM25 comparison unit test.
    terms = ('mcp', 'outbox', 'evidence', 'career', 'faiss', 'tool')

    def embed_query(self, text):
        return super().embed_query(text)[1:]


def build_fixture(root):
    fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
    ws = SqliteResumeRepository(root / 'workspace.sqlite')
    projects = LongTermRepository(ws)
    # Stable IDs make RRF's chunk-ID tie breaker reproducible across fresh DBs.
    identities = iter(uuid5(NAMESPACE_URL, f'bm25-diagnostic/{name}') for name in ('project', 'snapshot'))
    with patch('job_agent.resume_workspace.long_term.uuid4', side_effect=lambda: next(identities)):
        project = projects.create_project('fixture', ProjectCreate(name='BM25 diagnostic'))
        project = projects.publish_files('fixture', project['project_id'], fixture['files'], origin='zip')
    service = CodeRAGService(ws, embedding_backend=FixtureEmbedding())
    service.build('fixture', project['project_id'], project['current_snapshot'])
    return fixture, project, service


def compare_seen_corpus(root, tokenizers):
    """Seen dev sources only. Full original Gold ranges; no re-labeling or tuning."""
    path = ROOT / 'docs/evaluation/expansion/review-real-project-chinese-v3.json'
    data = EvaluationDataset.model_validate_json(path.read_text(encoding='utf-8'))
    docs = {doc.document_id: doc for doc in data.corpus.documents if doc.split == 'dev'}
    files = {doc.origin: doc.text for doc in docs.values()}
    ws = SqliteResumeRepository(root / 'seen.sqlite')
    projects = LongTermRepository(ws)
    identities = iter(uuid5(NAMESPACE_URL, f'bm25-seen/{name}') for name in ('project', 'snapshot'))
    with patch('job_agent.resume_workspace.long_term.uuid4', side_effect=lambda: next(identities)):
        project = projects.create_project('fixture', ProjectCreate(name='Seen Chinese dev regression'))
        project = projects.publish_files('fixture', project['project_id'], files, origin='zip')
    service = CodeRAGService(ws, embedding_backend=FixtureEmbedding())
    service.build('fixture', project['project_id'], project['current_snapshot'])
    variants = {}
    for name, tokenizer in tokenizers:
        rows = []
        with patch.object(bm25_index, 'tokenize_for_bm25', tokenizer):
            for case in (c for c in data.cases if c.split == 'dev'):
                for method in ('keyword', 'hybrid'):
                    start = perf_counter()
                    found = service.search('fixture', project['project_id'], CodeQuery(
                        snapshot_id=project['current_snapshot'], query=case.query, method=method,
                        limit=5, expand_relations=False, rerank=False))
                    refs = [service.validate_reference('fixture', EvidenceReference.model_validate(h['reference']))
                            for h in found['hits']]
                    paths = [r.path for r in refs]
                    gold_paths = {docs[g.document_id].origin for g in case.gold}
                    coverage, complete = [], []
                    for gold in case.gold:
                        lines = {line for ref in refs if ref.path == docs[gold.document_id].origin
                                 for line in range(ref.start_line, ref.end_line + 1)}
                        count = sum(line in lines for line in range(gold.start_line, gold.end_line + 1))
                        coverage.append(count / (gold.end_line - gold.start_line + 1))
                        complete.append(count == gold.end_line - gold.start_line + 1)
                    rows.append({'case_id': case.case_id, 'query': case.query, 'method': method,
                                 'answerable': case.answerable, 'paths': paths,
                                 'file_recall_at_5': len(gold_paths.intersection(paths)) / len(gold_paths) if gold_paths else None,
                                 'gold_line_coverage': sum(coverage) / len(coverage) if coverage else None,
                                 'gold_union_complete': (all(complete) if case.gold_requirement == 'all' else any(complete)) if complete else None,
                                 'validated_references': len(refs), 'method_used': found['method_used'],
                                 'elapsed_ms': (perf_counter() - start) * 1000})
        variants[name] = rows
    return {'dataset_sha256': sha256(path.read_bytes()).hexdigest(), 'split': 'dev',
            'note': 'Seen AI-candidate whole-range Gold; Fake Dense only, not human-supported semantic accuracy.',
            'variants': variants}


def compare_frozen_code(root, tokenizers):
    from scripts.eval_v3_code import run

    reports = {}
    for name, tokenizer in tokenizers:
        identities = iter(uuid5(NAMESPACE_URL, f'bm25-frozen/{key}') for key in ('project', 'snapshot'))
        path = root / f'frozen-{name}.json'
        with patch('job_agent.resume_workspace.long_term.uuid4', side_effect=lambda: next(identities)), \
                patch.object(bm25_index, 'tokenize_for_bm25', tokenizer), redirect_stdout(io.StringIO()):
            run(path)
        reports[name] = json.loads(path.read_text(encoding='utf-8'))
    before, after = reports['legacy']['rows'], reports['current']['rows']
    # All source text is ASCII. Exact per-query rankings must be unchanged, not
    # merely an aggregate Recall score. Original evaluator also checks frozen hash.
    assert [(r['method'], r['query_id'], r['returned_files'], r['returned_symbols']) for r in before] == [
        (r['method'], r['query_id'], r['returned_files'], r['returned_symbols']) for r in after]
    return {'identical_rankings': True, 'variants': {name: r['summary'] for name, r in reports.items()}}


def compare(root, repeats=10):
    fixture, project, service = build_fixture(root)
    result = {'fixture_sha256': sha256(FIXTURE.read_bytes()).hexdigest(),
              'note': 'Authored diagnostics and fixture vectors; not real Dense accuracy. No frozen-set tuning.',
              'variants': {}}
    current = bm25_index.tokenize_for_bm25
    tokenizers = (('legacy', legacy_tokenize), ('current', current))
    for name, tokenizer in tokenizers:
        with patch.object(bm25_index, 'tokenize_for_bm25', tokenizer):
            start = perf_counter()
            tokens = tokenizer('用户提交回答后进行权限校验 Evaluator has_complete_assessments')
            first_tokenize_ms = (perf_counter() - start) * 1000
            rows = []
            for case in fixture['cases']:
                row = {**case, 'methods': {}}
                for method in ('keyword', 'hybrid'):
                    request = CodeQuery(snapshot_id=project['current_snapshot'], query=case['query'],
                                        method=method, limit=3, expand_relations=False, rerank=False)
                    found = service.search('fixture', project['project_id'], request)
                    for hit in found['hits']:
                        ref = EvidenceReference.model_validate(hit['reference'])
                        service.validate_reference('fixture', ref)
                    paths = [hit['reference']['path'] for hit in found['hits']]
                    times = []
                    for _ in range(repeats):
                        start = perf_counter()
                        service.search('fixture', project['project_id'], request)
                        times.append((perf_counter() - start) * 1000)
                    row['methods'][method] = {
                        'paths': paths, 'gold_rank': paths.index(case['path']) + 1 if case['path'] in paths else None,
                        'quote_validated': True, 'method_used': found['method_used'],
                        'median_ms': median(times), 'max_ms': max(times)}
                rows.append(row)
            career = run_dense_bm25_comparison(
                load_career_benchmark(ROOT / 'tests/fixtures/career_retrieval'),
                dense_embedding_backend=CareerFixtureEmbedding(), dense_vector_index=InMemoryVectorIndex())
            result['variants'][name] = {
                'tokens': tokens, 'first_tokenize_ms': first_tokenize_ms, 'cases': rows,
                'career': career.to_dict(),
                'recall_at_3': {m: sum(r['methods'][m]['gold_rank'] is not None for r in rows) / len(rows)
                                for m in ('keyword', 'hybrid')},
                'recall_at_1': {m: sum(r['methods'][m]['gold_rank'] == 1 for r in rows) / len(rows)
                                for m in ('keyword', 'hybrid')}}
    result['seen_chinese'] = compare_seen_corpus(root, tokenizers)
    result['frozen_code'] = compare_frozen_code(root, tokenizers)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='bm25-', dir=args.output.parent) as folder:
        result = compare(Path(folder))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    for name, variant in result['variants'].items():
        print(name, variant['recall_at_1'], variant['recall_at_3'])
        print('career', {m: variant['career'][m] for m in ('bm25_metrics', 'rrf_metrics')})


if __name__ == '__main__':
    main()
