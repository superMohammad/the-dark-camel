from typing import TypedDict

from langgraph.graph import END, START, StateGraph

import state


class Loop(TypedDict, total=False):
    task: dict | None
    text: str
    steps: int
    tokens: int


def build(db, act, verify, report, max_attempts=3, checkpointer=None):
    def pick(loop: Loop):
        row = state.claim_next(db)
        return {"task": dict(row) if row else None}

    def work(loop: Loop):
        session = act(loop["task"])
        return {"text": session.text, "steps": session.steps, "tokens": session.tokens}

    def check(loop: Loop):
        task = loop["task"]
        passed, evidence = verify(task, loop["text"])
        state.close(db, task, passed, loop["text"], evidence, loop["steps"], loop["tokens"], max_attempts)
        return {}

    def finish(loop: Loop):
        report(db)
        return {}

    graph = StateGraph(Loop)
    graph.add_node("pick", pick)
    graph.add_node("act", work)
    graph.add_node("verify", check)
    graph.add_node("report", finish)
    graph.add_edge(START, "pick")
    graph.add_conditional_edges("pick", lambda loop: "act" if loop["task"] else "report", ["act", "report"])
    graph.add_edge("act", "verify")
    graph.add_edge("verify", "pick")
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer)
