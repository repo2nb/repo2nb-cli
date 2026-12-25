"""Teaching layout: files in dependency order, introduced by their own docstrings."""
import ast

from .imports import local_graph, parse
from .notebook import file_tag, make_markdown_cell, make_writefile_cell

_KEY = "repo2nb_tour"
_MAP = "map"


def reading_order(contents: dict, graph: dict) -> list[str]:
    """Documents first, then Python files after everything they import. Import cycles are tolerated."""
    order, seen = [], set()

    def visit(rel):
        if rel in seen:
            return
        seen.add(rel)
        for used in graph[rel]:
            visit(used)
        order.append(rel)

    # Start from files nothing imports, so each entry point follows its own building blocks.
    imported = {used for uses in graph.values() for used in uses}
    for rel in sorted(graph, key=lambda r: (r in imported, r)):
        visit(rel)
    others = sorted((rel for rel in contents if rel not in graph),
                    key=lambda r: (not r.lower().startswith("readme"), r))
    return others + order


def _map_text(order: list, graph: dict) -> str:
    lines = [f"{rel}  <-  {', '.join(graph[rel])}" if graph[rel] else rel for rel in order if rel in graph]
    return ("## 🗺️ Project map\n\nFiles appear in reading order: each one comes after the files it uses "
            "(shown after the arrow).\n\n```text\n" + "\n".join(lines) + "\n```")


def _intro_text(rel: str, source: str, graph: dict) -> str:
    text = f"### 📄 `{rel}`"
    tree = parse(source) if rel in graph else None
    if tree is None:
        return text
    if doc := ast.get_docstring(tree):
        text += f"\n\n{doc}"
    if graph[rel]:
        text += "\n\n**Uses:** " + ", ".join(f"`{used}`" for used in graph[rel])
    items = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            summary = (ast.get_docstring(node) or "").split("\n")[0]
            items.append(f"- `{node.name}`" + (f": {summary}" if summary else ""))
    if items:
        text += "\n\n**Defines:**\n" + "\n".join(items)
    return text


def _markdown(key: str, text: str):
    cell = make_markdown_cell(text)
    cell.metadata[_KEY] = key
    return cell


def tour_cells(contents: dict, prefix: str) -> list:
    graph = local_graph(contents)
    order = reading_order(contents, graph)
    cells = [_markdown(_MAP, _map_text(order, graph))] if graph else []
    for rel in order:
        cells.append(_markdown(rel, _intro_text(rel, contents[rel], graph)))
        cells.append(make_writefile_cell(rel, contents[rel], prefix=prefix))
    return cells


def refresh_tour(nb, contents: dict) -> bool:
    """Update generated explanations after a sync. New files are explained where sync put them."""
    graph = local_graph(contents)
    order = reading_order(contents, graph)
    changed, introduced, cells = False, set(), []
    for cell in nb.cells:
        key = cell.metadata.get(_KEY)
        if key:
            if key == _MAP:
                text = _map_text(order, graph)
            elif key in contents:
                text = _intro_text(key, contents[key], graph)
                introduced.add(key)
            else:
                changed = True
                continue
            if cell.source != text:
                cell.source, changed = text, True
        rel = (file_tag(cell) or {}).get("path")
        if rel in contents and rel not in introduced:
            cells.append(_markdown(rel, _intro_text(rel, contents[rel], graph)))
            introduced.add(rel)
            changed = True
        cells.append(cell)
    nb.cells = cells
    return changed
