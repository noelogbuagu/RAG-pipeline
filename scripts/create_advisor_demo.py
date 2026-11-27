"""Package fictional passages as uploadable DOCX files without paid API calls."""

import json
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZIP_DEFLATED, ZipFile

PROJECT_DIR = Path(__file__).resolve().parents[1]
FIXTURE = PROJECT_DIR / "examples" / "advisor-demo-cases.json"
DESTINATION = PROJECT_DIR / "data" / "advisor-demo" / "documents"
WORD_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def create_documents(destination: Path = DESTINATION) -> list[Path]:
    """Reuse existing files unchanged; verify hashes before indexing a frozen set."""
    destination.mkdir(parents=True, exist_ok=True)
    paths = []
    for passage in json.loads(FIXTURE.read_text())["passages"]:
        path = destination / f"fictional-{passage['id']}.docx"
        paths.append(path)
        if path.exists():
            continue
        document = Element(f"{{{WORD_NAMESPACE}}}document")
        body = SubElement(document, f"{{{WORD_NAMESPACE}}}body")
        for index, line in enumerate(
            [
                passage["source"],
                "Scope: fictional Example Club demonstration only. Not business policy.",
                "Effective date: not supplied. No real process approval is claimed.",
                passage["text"],
            ]
        ):
            paragraph = SubElement(body, f"{{{WORD_NAMESPACE}}}p")
            if index == 0:
                properties = SubElement(paragraph, f"{{{WORD_NAMESPACE}}}pPr")
                SubElement(
                    properties,
                    f"{{{WORD_NAMESPACE}}}pStyle",
                    {f"{{{WORD_NAMESPACE}}}val": "Title"},
                )
            run = SubElement(paragraph, f"{{{WORD_NAMESPACE}}}r")
            SubElement(run, f"{{{WORD_NAMESPACE}}}t").text = line
        with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
            archive.writestr(
                "[Content_Types].xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                "</Types>",
            )
            archive.writestr(
                "_rels/.rels",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
                "</Relationships>",
            )
            archive.writestr(
                "word/document.xml",
                tostring(document, encoding="utf-8", xml_declaration=True),
            )
    return paths


if __name__ == "__main__":
    for path in create_documents():
        print(path)
