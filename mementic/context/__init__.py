"""Context-pack retrieval, ranking, and rendering."""

from mementic.context.builder import (
    CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS,
    CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS,
    ContextPackResult,
    ContextPackStats,
    build_context_pack,
)
from mementic.context.ranking import (
    FIELD_WEIGHT_DESCRIPTION,
    FIELD_WEIGHT_RATIONALE,
    FIELD_WEIGHT_TITLE,
    MIN_SHOWN_PER_SECTION,
    document_frequencies,
    idf_weights,
    keyword_idf_score,
    rank_and_truncate,
    rank_keyword_section,
    truncate_ranked,
)
from mementic.context.render import (
    DEFAULT_EVOLUTION_MAX_TOKENS,
    format_constraint_line,
    format_evolution,
    format_merged_history,
)
from mementic.context.search import (
    RELATIVE_SCORE_CUTOFF,
    STOP_WORDS,
    ConstraintMatch,
    DecisionMatch,
    SearchResult,
    StoreSearchResult,
    normalize_query_terms,
    search_entries,
    search_store,
)

__all__ = [
    "CONTEXT_PACK_DEFAULT_MAX_CONSTRAINT_TOKENS",
    "CONTEXT_PACK_DEFAULT_MAX_DECISION_TOKENS",
    "DEFAULT_EVOLUTION_MAX_TOKENS",
    "FIELD_WEIGHT_DESCRIPTION",
    "FIELD_WEIGHT_RATIONALE",
    "FIELD_WEIGHT_TITLE",
    "MIN_SHOWN_PER_SECTION",
    "RELATIVE_SCORE_CUTOFF",
    "STOP_WORDS",
    "ConstraintMatch",
    "ContextPackResult",
    "ContextPackStats",
    "DecisionMatch",
    "SearchResult",
    "StoreSearchResult",
    "build_context_pack",
    "document_frequencies",
    "format_constraint_line",
    "format_evolution",
    "format_merged_history",
    "idf_weights",
    "keyword_idf_score",
    "normalize_query_terms",
    "rank_and_truncate",
    "rank_keyword_section",
    "search_entries",
    "search_store",
    "truncate_ranked",
]
