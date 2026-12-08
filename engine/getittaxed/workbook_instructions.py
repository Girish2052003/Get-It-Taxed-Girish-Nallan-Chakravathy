"""Read instruction text from ordinary cell notes and spreadsheet drawing anchors."""
from lxml import etree as ET

from .workbooks import NS, address, coordinates, relationships, rich_text, tag, xml
from .workbook_notes import EXCEL, VML, relpath

DRAWING = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
ART = "http://schemas.openxmlformats.org/drawingml/2006/main"


def related_instructions(package, sheet_part, sheet):
    understood = set()
    if relpath(sheet_part) not in package.namelist():
        return understood
    for kind, part in relationships(package, sheet_part).values():
        if kind not in {"comments", "drawing", "vmlDrawing"}:
            continue
        tree = xml(package, part)
        complete = True

        def instruction(kind, text, anchor=None):
            if text.strip():
                item = {"kind": kind, "part": part, "text": text}
                if anchor:
                    coordinates(anchor)
                    item["cell"] = anchor
                sheet["instructions"].append(item)

        if kind == "comments":
            for node in tree.iter(tag("comment")):
                instruction("comment", rich_text(node.find(tag("text"))), node.get("ref"))
            complete = tree.tag == tag("comments") and not list(tree.iter(tag("extLst")))
        elif kind == "drawing":
            for anchor in tree:
                origin = anchor.find(f"{{{DRAWING}}}from")
                loc = None
                if origin is not None:
                    loc = address(int(origin.findtext(f"{{{DRAWING}}}row")) + 1,
                                  int(origin.findtext(f"{{{DRAWING}}}col")) + 1)
                shapes = anchor.findall(f"{{{DRAWING}}}sp")
                if not shapes or any(ET.QName(n).localname not in
                                     {"from", "to", "pos", "ext", "clientData", "sp"} for n in anchor):
                    complete = False
                for shape in shapes:
                    body = shape.find(f"{{{DRAWING}}}txBody")
                    if body is None or list(shape.iter(f"{{{ART}}}blip")) or list(shape.iter(f"{{{ART}}}fld")):
                        complete = False
                    if body is not None:
                        paragraphs = ["".join((n.text or "") if n.tag == f"{{{ART}}}t" else "\n"
                                               for n in p.iter() if n.tag in {f"{{{ART}}}t", f"{{{ART}}}br"})
                                      for p in body.findall(f"{{{ART}}}p")]
                        instruction("textbox", "\n".join(paragraphs), loc)
                    for prop in shape.iter(f"{{{DRAWING}}}cNvPr"):
                        for attr in ("title", "descr"):
                            instruction("textbox", prop.get(attr, ""), loc)
                if not shapes or len(shapes) > 1:
                    complete = False
            if tree.tag != f"{{{DRAWING}}}wsDr":
                complete = False
        else:
            for shape in tree.iter(f"{{{VML}}}shape"):
                data = shape.find(f"{{{EXCEL}}}ClientData")
                if data is not None and data.get("ObjectType") == "Note":
                    continue
                complete = False
                body = shape.find(f"{{{VML}}}textbox")
                if body is not None:
                    instruction("textbox", "".join(body.itertext()))
            if any(ET.QName(n).localname not in {"shape", "shapetype", "shapelayout"} for n in tree):
                complete = False
        if complete:
            understood.add(part)
    return understood
