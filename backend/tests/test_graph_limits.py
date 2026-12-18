from collections import OrderedDict

from app.models.schemas import Paper, Reference
from app.services import graph_service as service


def test_shared_reference_requires_distinct_sources(monkeypatch):
    monkeypatch.setattr(service, "_graphs", OrderedDict())
    ref = Reference(id="r", title="A repeated reference", year=2021)
    first = Paper(id="a", filename="a.pdf", references=[ref, ref])
    isolated = service.build_citation_graph([first])
    assert len(isolated.nodes) == 1 and not isolated.edges
    assert not isolated.nodes[0].is_cornerstone
    second = Paper(id="b", filename="b.pdf", references=[ref])
    graph = service.build_citation_graph([first, second])
    assert len(graph.edges) == 2
    assert [n.citations for n in graph.nodes if n.is_cornerstone] == [2]


def test_recent_graph_is_kept_when_another_expires(monkeypatch):
    monkeypatch.setattr(service, "_GRAPH_LIMIT", 2)
    monkeypatch.setattr(service, "_graphs", OrderedDict())
    items = [Paper(id="a", filename="a.pdf")]
    first = service.build_citation_graph(items)
    second = service.build_citation_graph(items)
    assert service.get_graph(first.graph_id) is first
    third = service.build_citation_graph(items)
    assert service.get_graph(second.graph_id) is None
    assert service.get_graph(first.graph_id) is first
    assert service.get_graph(third.graph_id) is third
