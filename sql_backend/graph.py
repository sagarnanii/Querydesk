from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import SQLAgentState

builder = StateGraph(SQLAgentState)
for step in (
    nodes.input_guardrail,
    nodes.discover_schema,
    nodes.context,
    nodes.generate_sql,
    nodes.validate_query,
    nodes.human_approval_node,
    nodes.execute_query,
    nodes.generate_answer,
):
    builder.add_node(step.__name__, step)


def routes(node, paths):
    builder.add_conditional_edges(
        node, lambda state: paths.get(state["status"], END), list(set(paths.values()) | {END})
    )


builder.add_edge(START, "input_guardrail")
routes("input_guardrail", {"pending": "discover_schema"})
routes("discover_schema", {"pending": "context"})
builder.add_edge("context", "generate_sql")
routes("generate_sql", {"generated": "validate_query"})
routes("validate_query", {"valid": "human_approval_node", "retry": "generate_sql"})
routes("human_approval_node", {"approved": "execute_query", "edited": "validate_query"})
routes("execute_query", {"success": "generate_answer", "retry": "generate_sql"})
builder.add_edge("generate_answer", END)
