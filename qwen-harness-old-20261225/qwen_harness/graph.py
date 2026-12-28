from dataclasses import dataclass, field
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class Node:
    name: str
    run: Callable[[dict], dict]


@dataclass
class Graph:
    """Minimal workflow graph. Each node receives the state dict and returns a
    partial update merged back in. Edges are either plain (always go to `to`)
    or conditional (a router function returns the next node name).
    Cycles are allowed; the caller sets `recursion_limit`."""

    nodes: dict[str, Node] = field(default_factory=dict)
    edges: dict[str, str] = field(default_factory=dict)
    conditional: dict[str, Callable[[dict], str]] = field(default_factory=dict)
    entry: Optional[str] = None
    end: str = "__end__"

    def add_node(self, name: str, run: Callable[[dict], dict]) -> "Graph":
        self.nodes[name] = Node(name=name, run=run)
        return self

    def set_entry(self, name: str) -> "Graph":
        self.entry = name
        return self

    def add_edge(self, source: str, target: str) -> "Graph":
        self.edges[source] = target
        return self

    def add_conditional(self, source: str, router: Callable[[dict], str]) -> "Graph":
        self.conditional[source] = router
        return self

    def run(
        self,
        initial: dict,
        recursion_limit: int = 1_000_000,
        on_step: Optional[Callable[[str, dict], None]] = None,
    ) -> dict:
        if self.entry is None:
            raise ValueError("graph has no entry node")
        state: dict[str, Any] = dict(initial)
        current = self.entry
        for _ in range(recursion_limit):
            if current == self.end:
                return state
            if current not in self.nodes:
                raise KeyError(f"graph has no node named {current!r}")
            update = self.nodes[current].run(state) or {}
            if not isinstance(update, dict):
                raise TypeError(f"node {current!r} must return a dict, got {type(update).__name__}")
            state.update(update)
            if on_step is not None:
                on_step(current, state)
            if current in self.conditional:
                current = self.conditional[current](state)
            elif current in self.edges:
                current = self.edges[current]
            else:
                return state
        raise RuntimeError(f"graph exceeded recursion_limit={recursion_limit}")
