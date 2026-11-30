"""Chinese search terms, legacy ASCII compatibility and actual Code RAG contracts."""
from collections import Counter
from types import SimpleNamespace

import pytest

from job_agent.knowledge import bm25_index
from job_agent.knowledge.bm25_index import BM25Index, BM25TokenizerError, tokenize_for_bm25
from job_agent.knowledge.contracts import KnowledgeChunk
from job_agent.resume_workspace.code_rag import CodeQuery, CodeRAGService
from job_agent.resume_workspace.evidence_reference import EvidenceReference
from scripts.compare_bm25_tokenization import build_fixture, legacy_tokenize


@pytest.mark.parametrize(('text', 'expected'), [
    ('getUserProfile', ['get', 'user', 'profile']),
    ('HTTPResponseCode', ['http', 'response', 'code']),
    ('has_complete_assessments', ['has', 'complete', 'assessments']),
    ('interview_incomplete_semantic_review', ['interview', 'incomplete', 'semantic', 'review']),
    ('HTTP2ResponseCode v3_2026 foo42Bar', ['http2', 'response', 'code', 'v3', '2026', 'foo42', 'bar']),
    ('', []), (' \t\n!!!，。🙂', []), ('12345', ['12345']),
])
def test_original_ascii_and_empty_contract(text, expected):
    assert tokenize_for_bm25(text) == expected == legacy_tokenize(text)


def test_chinese_words_and_search_subwords():
    tokens = tokenize_for_bm25('用户提交回答后进行权限校验')
    assert {'用户', '提交', '回答', '权限', '校验'} <= set(tokens)
    assert '权' not in tokens and '限' not in tokens
    # Search mode retains the compound AND shorter dictionary terms.
    assert {'南京', '南京市', '长江', '大桥', '长江大桥'} <= set(tokenize_for_bm25('南京市长江大桥'))


def test_mixed_text_preserves_code_terms_and_normalization():
    tokens = tokenize_for_bm25('Evaluator评分遗漏Rubric，has_complete_assessments权限校验 HTTPResponseCode42')
    assert {'评分', '遗漏', '权限', '校验'} <= set(tokens)
    assert [t for t in tokens if t.isascii()] == [
        'evaluator', 'rubric', 'has', 'complete', 'assessments', 'http', 'response', 'code42']


def test_long_continuous_chinese_and_code_text_is_not_truncated():
    text = '权限校验' * 10000 + ' getUserProfile ' * 1000
    counts = Counter(tokenize_for_bm25(text))
    assert counts['权限'] == counts['校验'] == 10000
    assert counts['get'] == counts['user'] == counts['profile'] == 1000


def test_only_chinese_spans_are_sent_to_jieba(monkeypatch):
    calls = []

    class Spy:
        def lcut_for_search(self, text, *, HMM):
            calls.append((text, HMM))
            return [text]

    monkeypatch.setattr(bm25_index, '_chinese_tokenizer', lambda: Spy())
    assert tokenize_for_bm25('getUserProfile权限校验 Rubric评分') == [
        'get', 'user', 'profile', '权限校验', 'rubric', '评分']
    assert calls == [('权限校验', False), ('评分', False)]


@pytest.fixture
def isolated_tokenizer_cache():
    bm25_index._chinese_tokenizer.cache_clear()
    yield
    bm25_index._chinese_tokenizer.cache_clear()


def test_missing_jieba_fails_explicitly_without_chinese_fallback(monkeypatch, isolated_tokenizer_cache):
    def missing(name):
        assert name == 'jieba'
        raise ModuleNotFoundError('jieba')

    monkeypatch.setattr(bm25_index, 'import_module', missing)
    for _ in range(2):
        with pytest.raises(BM25TokenizerError, match='requires jieba'):
            tokenize_for_bm25('权限校验')
    assert tokenize_for_bm25('getUserProfile') == ['get', 'user', 'profile']
    assert tokenize_for_bm25('') == []


def test_initialization_failure_is_explicit_and_not_cached(monkeypatch, isolated_tokenizer_cache):
    attempts = []

    class Broken:
        def initialize(self):
            attempts.append(1)
            raise OSError('dictionary unavailable')

    monkeypatch.setattr(bm25_index, 'import_module', lambda name: SimpleNamespace(Tokenizer=Broken))
    for _ in range(2):
        with pytest.raises(BM25TokenizerError, match='initialization failed') as exc:
            tokenize_for_bm25('评分')
        assert isinstance(exc.value.__cause__, OSError)
    assert len(attempts) == 2


def test_bm25_index_and_query_share_word_and_code_tokens():
    text = 'Evaluator 评分遗漏 Rubric；has_complete_assessments 权限校验'
    chunk = KnowledgeChunk(chunk_id='evaluation', document_id='d', document_version=1,
                           document_content_hash='a' * 64, text=text, chunk_index=0,
                           start_offset=0, end_offset=len(text))
    index = BM25Index()
    index.add([chunk])
    for query in ('评分', '权限', '校验', 'has_complete_assessments', 'Evaluator 评分遗漏 Rubric'):
        assert index.search(query=query, limit=1)[0].score > 0
    # A single shared character is no longer enough to match an unrelated word.
    assert index.search(query='权', limit=1)[0].score == 0


@pytest.fixture
def code_data(tmp_path):
    return build_fixture(tmp_path)


@pytest.mark.parametrize('method', ['keyword', 'hybrid'])
@pytest.mark.parametrize('case_index', range(8))
def test_real_code_rag_retrieves_expected_evidence(code_data, case_index, method):
    fixture, project, service = code_data
    case = fixture['cases'][case_index]
    request = CodeQuery(snapshot_id=project['current_snapshot'], query=case['query'], method=method,
                        limit=3, expand_relations=False, rerank=False)
    result = service.search('fixture', project['project_id'], request)
    if method == 'hybrid' and case['id'] == 'A':
        # Fake Dense ranks errors first and BM25 ranks evaluation first. RRF
        # gives both the same maximum score; the stable chunk-ID tie breaker wins.
        assert [h['reference']['path'] for h in result['hits'][:2]] == [
            'interview/errors.py', case['path']]
        assert result['hits'][0]['score'] == result['hits'][1]['score']
    else:
        assert result['hits'][0]['reference']['path'] == case['path']
    assert result['method_used'] == method  # Hybrid must actually fuse, not silently fall back.
    for hit in result['hits']:
        ref = EvidenceReference.model_validate(hit['reference'])
        assert service.validate_reference('fixture', ref) == ref
        assert ref.quote == ''.join(fixture['files'][ref.path].splitlines(keepends=True)[ref.start_line-1:ref.end_line])
    # A fresh service reads the existing source index with the same tokenization.
    reopened = CodeRAGService(service.workspace, embedding_backend=service.embedding_backend)
    assert [h['reference'] for h in reopened.search('fixture', project['project_id'], request)['hits']] == [
        h['reference'] for h in result['hits']]
