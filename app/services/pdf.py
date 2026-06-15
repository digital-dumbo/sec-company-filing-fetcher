from pathlib import Path
from typing import Protocol


class PdfConverter(Protocol):
    def convert(self, *, html: bytes, source_url: str, output_path: Path) -> Path: ...


class WeasyPrintPdfConverter:
    def convert(self, *, html: bytes, source_url: str, output_path: Path) -> Path:
        from weasyprint import HTML

        output_path.parent.mkdir(parents=True, exist_ok=True)
        HTML(string=html.decode("utf-8", errors="replace"), base_url=source_url).write_pdf(
            output_path
        )
        return output_path
