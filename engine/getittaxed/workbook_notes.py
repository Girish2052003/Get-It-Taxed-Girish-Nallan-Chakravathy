"""OOXML cell notes and evidence navigation, without rebuilding the template."""
import posixpath
import re
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from lxml import etree as ET
from openpyxl.comments.shape_writer import ShapeWriter

from .workbooks import NS, REL, bounds, coordinates, rich_text, tag, xml
from .ooxml_text import encode_xstring

PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
VML = "urn:schemas-microsoft-com:vml"
EXCEL = "urn:schemas-microsoft-com:office:excel"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
RID = "{" + REL + "}id"
DATA_EXTENSIONS = {".html", ".htm", ".csv", ".json", ".jsonl", ".txt", ".pdf", ".xlsx", ".xls",
                   ".xlsb", ".xlsm", ".ods", ".tsv", ".parquet", ".xml", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}


def evidence_target(raw):
    """Allow explicit HTTP(S), local data files or evidence files relative to the report."""
    if not isinstance(raw, str) or not raw or len(raw) > 4000 or raw != raw.strip():
        raise ValueError("Invalid evidence hyperlink")
    decoded = unquote(raw)
    if re.search(r"[\x00-\x1f\x7f\\]", decoded) or decoded.lstrip().startswith(("=", "+", "-", "@", "//")):
        raise ValueError("Unsafe evidence hyperlink")
    uri = urlsplit(raw)
    if uri.scheme not in ("", "file", "http", "https") or uri.username or uri.password:
        raise ValueError("Unsupported evidence hyperlink scheme or credentials")
    if uri.scheme in ("http", "https"):
        if not uri.hostname or any(ch.isspace() for ch in uri.netloc) or "%" in uri.netloc:
            raise ValueError("Evidence URL requires a host")
        if uri.port is not None and not 1 <= uri.port <= 65535:
            raise ValueError("Invalid evidence URL port")
        # Percent-encoded separators can identify different remote resources.
        # Keep valid URL escapes intact and quote only literal unsafe characters.
        if re.search(r"%(?![0-9A-Fa-f]{2})", raw):
            raise ValueError("Malformed evidence URL escape")
        reserved = "%-._~!$&'()*+,;=:@/"
        return urlunsplit((uri.scheme, uri.netloc, quote(uri.path, safe=reserved),
                           quote(uri.query, safe=reserved + "?"), quote(uri.fragment, safe=reserved + "?")))
    else:
        path = unquote(uri.path)
        if uri.netloc or uri.query or path.startswith("//") or (".." in path.split("/")):
            raise ValueError("Unsafe local evidence target")
        if uri.scheme == "file" and not path.startswith("/"):
            raise ValueError("A local file URI needs an absolute path")
        if not uri.scheme and path.startswith("/"):
            raise ValueError("An absolute source path requires a file URI")
        if PurePosixPath(path).suffix.lower() not in DATA_EXTENSIONS:
            raise ValueError("Unsupported local evidence file type")
        if ":" in re.sub(r"^/[A-Za-z]:/", "/", path):
            raise ValueError("Unsafe local file name")
    return urlunsplit((uri.scheme, uri.netloc, quote(unquote(uri.path), safe="/:-._~"),
                       uri.query, quote(unquote(uri.fragment), safe="-._~!$&'()*+,;=:@/?")))


def relpath(part):
    folder, base = posixpath.split(part)
    return posixpath.join(folder, "_rels", base + ".rels")


def _insert_before(tree, node, later):
    for child in tree:
        if child.tag in later:
            child.addprevious(node)
            return
    tree.append(node)


def _node_text(text_node, text):
    # Comments originally represented by a plain t must stay valid when extended.
    raw = text_node.find(tag("t"))
    if raw is not None:
        text_node.remove(raw)
        ET.SubElement(text_node, tag("r")).append(raw)
    run = ET.Element(tag("r"))
    _insert_before(text_node, run, {tag("rPh"), tag("phoneticPr")})
    t = ET.SubElement(run, tag("t"))
    t.set(XML_SPACE, "preserve")
    t.text = encode_xstring(text)


class NoteParts:
    def __init__(self, package):
        self.package = package
        self.existing = set(package.namelist())
        self.changed = {}
        self.types = xml(package, "[Content_Types].xml")

    def part(self, path, root_tag, namespace=None):
        if path not in self.changed:
            if path in self.existing:
                self.changed[path] = xml(self.package, path)
            else:
                self.changed[path] = ET.Element(root_tag, nsmap={None: namespace} if namespace else None)
        return self.changed[path]

    def unique(self, base, suffix, mime):
        number = 1
        while (part := f"{base}{number}{suffix}") in self.existing or part in self.changed:
            number += 1
        ET.SubElement(self.types, f"{{{CONTENT}}}Override", PartName="/" + part, ContentType=mime)
        self.changed["[Content_Types].xml"] = self.types
        return part

    def annotate(self, tree, sheet, part, annotations, warnings):
        rels = self.part(relpath(part), f"{{{PACKAGE_REL}}}Relationships", PACKAGE_REL)
        ids = {n.get("Id"): n for n in rels}
        counter = 0

        def relation(kind, target, external=False):
            nonlocal counter
            while (ident := f"rIdAudit{counter}") in ids:
                counter += 1
            attrs = {"Id": ident, "Type": f"{REL}/{kind}", "Target": target}
            if external:
                attrs["TargetMode"] = "External"
            ids[ident] = ET.SubElement(rels, f"{{{PACKAGE_REL}}}Relationship", attrs)
            return ident

        folder = posixpath.dirname(part)

        def internal_path(node):
            target = node.get("Target")
            if node.get("TargetMode") == "External":
                raise ValueError("A comment or drawing part cannot be external")
            return target[1:] if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))

        comment_rel = [n for n in rels if n.get("Type", "").endswith("/comments")]
        if len(comment_rel) > 1:
            raise ValueError("Ambiguous worksheet comment relationships")
        if comment_rel:
            comment_path = internal_path(comment_rel[0])
        else:
            comment_path = self.unique("xl/comments/audit", ".xml",
                                       "application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml")
            relation("comments", posixpath.relpath(comment_path, folder))
        comments = self.part(comment_path, tag("comments"), NS)
        if comment_rel and comment_path not in self.existing:
            raise ValueError("Missing worksheet comments part")
        if comments.tag != tag("comments"):
            raise ValueError("Worksheet comment relationship has an unexpected target")
        authors = comments.find(tag("authors"))
        if authors is None:
            authors = ET.SubElement(comments, tag("authors"))
        names = [a.text for a in authors.findall(tag("author"))]
        if "Get It Taxed" in names:
            author_id = names.index("Get It Taxed")
        else:
            author_id = len(names)
            ET.SubElement(authors, tag("author")).text = "Get It Taxed"
        comment_list = comments.find(tag("commentList"))
        if comment_list is None:
            comment_list = ET.SubElement(comments, tag("commentList"))
        by_cell = {n.get("ref"): n for n in comment_list.findall(tag("comment"))}

        legacy = tree.find(tag("legacyDrawing"))
        if legacy is None:
            vml_path = self.unique("xl/drawings/auditNotes", ".vml",
                                   "application/vnd.openxmlformats-officedocument.vmlDrawing")
            legacy = ET.Element(tag("legacyDrawing"), {RID: relation("vmlDrawing", posixpath.relpath(vml_path, folder))})
            _insert_before(tree, legacy, {tag(k) for k in ("legacyDrawingHF", "picture", "oleObjects", "controls", "webPublishItems", "tableParts", "extLst")})
        else:
            drawing_rel = ids.get(legacy.get(RID))
            if drawing_rel is None or not drawing_rel.get("Type", "").endswith("/vmlDrawing"):
                raise ValueError("Invalid worksheet VML relationship")
            vml_path = internal_path(drawing_rel)
            if vml_path not in self.existing:
                raise ValueError("Missing worksheet VML drawing")
        shapes = self.part(vml_path, "xml")
        if ET.QName(shapes).localname != "xml":
            raise ValueError("Worksheet VML relationship has an unexpected target")
        writer = ShapeWriter([])
        if shapes.find(f"{{{VML}}}shapetype[@id='_x0000_t202']") is None:
            writer.add_comment_shapetype(shapes)
        shape_ids = set(shapes.xpath("//@id"))
        shape_id = 1025
        shape_by_position = {}
        for shape in shapes.iter(f"{{{VML}}}shape"):
            data = shape.find(f"{{{EXCEL}}}ClientData[@ObjectType='Note']")
            if data is not None:
                shape_by_position[(data.findtext(f"{{{EXCEL}}}Row"), data.findtext(f"{{{EXCEL}}}Column"))] = shape

        hyperlinks = tree.find(tag("hyperlinks"))
        occupied = set()
        occupied_ranges = []
        if hyperlinks is not None:
            for link in hyperlinks.findall(tag("hyperlink")):
                ref = link.get("ref").replace("$", "")
                if ":" in ref:
                    occupied_ranges.append(bounds(ref))
                else:
                    occupied.add(ref)
        # Excel may display a URL as the value of an otherwise empty linked
        # cell. Preserve the empty value or unknown formula cache in that case.
        populated = {c.get("r") for c in tree.iter(tag("c"))
                     if c.findtext(tag("v")) not in (None, "") or c.find(tag("is")) is not None}
        link_ids = {}
        for item in annotations:
            cell = item["cell"]
            row, col = coordinates(cell)
            target = evidence_target(item["hyperlink"]) if item.get("hyperlink") is not None else None
            note = item["text"]
            if not isinstance(note, str) or not note.strip():
                raise ValueError("Expected explanatory annotation text")
            if target:
                note += "\nEvidence: " + target
            comment = by_cell.get(cell)
            if comment is None:
                comment = ET.SubElement(comment_list, tag("comment"), ref=cell, authorId=str(author_id))
                text = ET.SubElement(comment, tag("text"))
            else:
                text = comment.find(tag("text"))
                note = "\n\nGet It Taxed\n" + note
            if len((rich_text(text) + note).encode("utf-16-le")) // 2 > 32767:
                raise ValueError("Cell annotation exceeds Excel's text limit")
            _node_text(text, note)
            pos = (str(row - 1), str(col - 1))
            shape = shape_by_position.get(pos)
            if shape is None:
                while f"_x0000_s{shape_id:04d}" in shape_ids:
                    shape_id += 1
                writer.add_comment_shape(shapes, shape_id, cell, 90, 300)
                shape = shapes[-1]
                shape_id += 1
            if not target:
                continue
            existing_link = cell in occupied or any(a <= row <= c and b <= col <= d for a, b, c, d in occupied_ranges)
            if cell not in populated or existing_link:
                # The original worksheet hyperlink stays intact. The note carries the
                # URI and its VML shape has the secondary click target.
                if shape.get("href") is None:
                    shape.set("href", target)
                if existing_link:
                    warnings.append({"category": "existing_hyperlink", "sheet": sheet, "cell": cell, "evidence": target})
                continue
            if hyperlinks is None:
                hyperlinks = ET.Element(tag("hyperlinks"))
                later = ("printOptions", "pageMargins", "pageSetup", "headerFooter", "rowBreaks", "colBreaks",
                         "customProperties", "cellWatches", "ignoredErrors", "smartTags", "drawing", "legacyDrawing",
                         "legacyDrawingHF", "picture", "oleObjects", "controls", "webPublishItems", "tableParts", "extLst")
                _insert_before(tree, hyperlinks, {tag(k) for k in later})
            if target not in link_ids:
                link_ids[target] = relation("hyperlink", target, external=True)
            ET.SubElement(hyperlinks, tag("hyperlink"), {"ref": cell, RID: link_ids[target]})
