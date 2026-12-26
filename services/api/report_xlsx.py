"""Write a small text-and-number workbook without spreadsheet formulas."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from xml.etree import ElementTree as XML
from zipfile import ZIP_DEFLATED, ZipFile

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
SPEC = "application/vnd.openxmlformats-officedocument.spreadsheetml"
type Cell = str | int | Decimal | datetime | None
type Sheet = tuple[str, Sequence[Sequence[Cell]]]


def _wire(node: XML.Element) -> bytes:
    buffer = BytesIO()
    XML.ElementTree(node).write(buffer, encoding="utf-8", xml_declaration=True)
    return buffer.getvalue()


def _worksheet(rows: Sequence[Sequence[Cell]]) -> bytes:
    sheet = XML.Element("worksheet", xmlns=MAIN)
    data = XML.SubElement(sheet, "sheetData")
    for row_index, values in enumerate(rows, start=1):
        row = XML.SubElement(data, "row", r=str(row_index))
        for column, value in enumerate(values):
            if not 0 <= column < 26:
                raise ValueError("Worksheet has more than 26 columns")
            reference = chr(65 + column) + str(row_index)
            cell = XML.SubElement(row, "c", r=reference)
            if value is None:
                continue
            if isinstance(value, int | Decimal):
                XML.SubElement(cell, "v").text = str(value)
            else:
                cell.set("t", "inlineStr")
                XML.SubElement(XML.SubElement(cell, "is"), "t").text = (
                    value.isoformat() if isinstance(value, datetime) else value
                )
    return _wire(sheet)


def workbook(sheets: Sequence[Sheet]) -> bytes:
    data = BytesIO()
    root = XML.Element("Types", xmlns=TYPES)
    XML.SubElement(
        root,
        "Default",
        Extension="rels",
        ContentType="application/vnd.openxmlformats-package.relationships+xml",
    )
    XML.SubElement(root, "Default", Extension="xml", ContentType="application/xml")
    XML.SubElement(
        root, "Override", PartName="/xl/workbook.xml", ContentType=f"{SPEC}.sheet.main+xml"
    )
    package = XML.Element("Relationships", xmlns=PACKAGE_REL)
    XML.SubElement(
        package,
        "Relationship",
        Id="rId1",
        Type=f"{OFFICE_REL}/officeDocument",
        Target="xl/workbook.xml",
    )
    index = XML.Element("workbook", {"xmlns": MAIN, "xmlns:r": OFFICE_REL})
    listed = XML.SubElement(index, "sheets")
    relationships = XML.Element("Relationships", xmlns=PACKAGE_REL)
    with ZipFile(data, "w", ZIP_DEFLATED) as archive:
        for number, (name, rows) in enumerate(sheets, start=1):
            target = f"worksheets/sheet{number}.xml"
            rid = f"rId{number}"
            XML.SubElement(listed, "sheet", {"name": name, "sheetId": str(number), "r:id": rid})
            XML.SubElement(
                relationships, "Relationship", Id=rid, Type=f"{OFFICE_REL}/worksheet", Target=target
            )
            XML.SubElement(
                root, "Override", PartName=f"/xl/{target}", ContentType=f"{SPEC}.worksheet+xml"
            )
            archive.writestr(f"xl/{target}", _worksheet(rows))
        archive.writestr("[Content_Types].xml", _wire(root))
        archive.writestr("_rels/.rels", _wire(package))
        archive.writestr("xl/workbook.xml", _wire(index))
        archive.writestr("xl/_rels/workbook.xml.rels", _wire(relationships))
    return data.getvalue()
