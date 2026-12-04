"""Build a small demo ContextGraph for the Explorer: python make_sample_graph.py <out.json>"""
import os
import sys

from semantica.context import ContextGraph

out = sys.argv[1] if len(sys.argv) > 1 else "data/sample_graph.json"
g = ContextGraph()
nodes = [
    ("python", "language", "Python programming language"),
    ("typescript", "language", "TypeScript programming language"),
    ("fastapi", "framework", "FastAPI web framework"),
    ("react", "framework", "React UI library"),
    ("sigma", "library", "Sigma.js graph renderer"),
    ("semantica", "project", "Semantica semantic layer"),
    ("explorer", "project", "Semantica Knowledge Explorer"),
    ("guido", "person", "Guido van Rossum"),
    ("anders", "person", "Anders Hejlsberg"),
    ("neo4j", "database", "Neo4j graph database"),
]
edges = [
    ("guido", "python", "created"),
    ("anders", "typescript", "created"),
    ("python", "fastapi", "enables"),
    ("typescript", "react", "used_with"),
    ("semantica", "python", "written_in"),
    ("semantica", "fastapi", "uses"),
    ("semantica", "neo4j", "integrates_with"),
    ("explorer", "react", "uses"),
    ("explorer", "sigma", "uses"),
    ("explorer", "typescript", "written_in"),
    ("explorer", "semantica", "part_of"),
]
for node_id, node_type, content in nodes:
    g.add_node(node_id, node_type, content=content)
for src, dst, kind in edges:
    g.add_edge(src, dst, kind)

os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
g.save_to_file(out)
check = ContextGraph()
check.load_from_file(out)
s = check.stats()
assert s["node_count"] == len(nodes) and s["edge_count"] == len(edges), s
print(f"wrote {out}: {s['node_count']} nodes, {s['edge_count']} edges")
