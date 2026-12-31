from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .audit import write_event
from .graph import builder

STEPS = {
    "input_guardrail": "Check request",
    "discover_schema": "Load permitted schema",
    "context": "Resolve context and retrieve definitions",
    "generate_sql": "Prepare SQL or response",
    "validate_query": "Validate permissions, SQL and business rules",
    "human_approval_node": "Record decision",
    "execute_query": "Run read-only SQL",
    "generate_answer": "Summarize result",
}


class Conversation:
    """Server-side session scope. UI inputs cannot supply graph state or checkpoint IDs."""

    def __init__(self, directory, session_id, database, role, mode):
        self.session_id = session_id
        self.thread = uuid4().hex
        self.database, self.role, self.mode = database, role, mode
        self.config = {"configurable": {"thread_id": self.thread}, "recursion_limit": 45}
        self.path = str(directory / "checkpoints.db")
        self.audit = directory / "audit.db"
        self.state = {}
        self.history = []
        self.steps = []

    @property
    def pending(self):
        return self.state.get("status") == "valid"

    def clear(self):
        with SqliteSaver.from_conn_string(self.path) as saver:
            saver.delete_thread(self.thread)
        self.history.clear()
        self.state = {}
        self.steps = []

    def ask(self, question, *, kind="question", sql="", callback=None):
        if self.pending:
            raise ValueError("Resolve the open review first.")
        self.steps = []
        return self._run(
            {
                "question": question,
                "database": self.database,
                "role": self.role,
                "mode": self.mode,
                "request_id": uuid4().hex,
                "kind": kind,
                "submitted_sql": sql,
            },
            callback,
        )

    def decide(self, action, query, callback=None, on_rows=None):
        if not self.pending:
            raise ValueError("No outstanding approval.")
        return self._run(Command(resume={"action": action, "query": query}), callback, on_rows)

    def _same_request(self, saved):
        return (
            saved.values.get("request_id") == self.state["request_id"]
            and saved.values.get("scope") == f"{self.database}/{self.role}/{self.mode}"
        )

    def recover_completed(self):
        """Restore a finished checkpoint after a rerun interrupted the UI during approval."""
        if not self.pending:
            return False
        with SqliteSaver.from_conn_string(self.path) as saver:
            saved = builder.compile(checkpointer=saver).get_state(self.config)
        if (
            not self._same_request(saved)
            or saved.interrupts
            or saved.next
            or saved.values.get("status") not in {"success", "rejected", "error"}
        ):
            return False
        self.steps.append("Restored completed request")
        self._record(saved.values)
        return True

    def _run(self, payload, callback, on_rows=None):
        with SqliteSaver.from_conn_string(self.path) as saver:
            agent = builder.compile(checkpointer=saver)
            if isinstance(payload, Command):
                saved = agent.get_state(self.config)
                if (
                    not saved.interrupts
                    or not self._same_request(saved)
                    or saved.values.get("validated_query") != self.state.get("validated_query")
                ):
                    raise ValueError("This approval has expired.")
            for update in agent.stream(payload, self.config, stream_mode="updates"):
                for node, delta in update.items():
                    if node not in STEPS:
                        continue
                    label = STEPS[node]
                    if delta.get("status") == "retry":
                        label += " · retry requested"
                    self.steps.append(label)
                    if callback:
                        callback(label)
                    if on_rows and node == "execute_query" and delta.get("status") == "success":
                        on_rows(delta["result"])
            completed = agent.get_state(self.config).values
        return self._record(completed)

    def _record(self, state):
        self.state = state
        write_event(self.audit, self.session_id, self.state)
        if not self.pending:
            self.history.insert(
                0,
                {
                    k: self.state.get(k)
                    for k in (
                        "question",
                        "resolved",
                        "status",
                        "approved_query",
                        "answer",
                        "kind",
                        "request_id",
                    )
                },
            )
            del self.history[30:]
        return self.state
