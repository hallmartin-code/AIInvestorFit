"""Report renderers: one-page PDF, structured JSON record, and the blank
structure template that defines the report's sections and fields."""

from .docx_export import DOCX_MIME, build_docx, generate_docx_bytes
from .json_export import (
    RECORD_TYPE,
    SCHEMA_VERSION,
    build_record,
    export_batch,
    export_json,
    record_to_json,
)
from .pdf_generator import (
    OnePageReport,
    default_report_path,
    generate_pdf_bytes,
    generate_pdf_report,
)
from .template import (
    TEMPLATE_PATH,
    TemplateReport,
    blank_match_result,
    load_template,
    render_template_pdf,
    template_fields,
)

__all__ = [
    "DOCX_MIME",
    "OnePageReport",
    "build_docx",
    "generate_docx_bytes",
    "RECORD_TYPE",
    "SCHEMA_VERSION",
    "TEMPLATE_PATH",
    "TemplateReport",
    "blank_match_result",
    "build_record",
    "default_report_path",
    "export_batch",
    "export_json",
    "generate_pdf_bytes",
    "generate_pdf_report",
    "load_template",
    "record_to_json",
    "render_template_pdf",
    "template_fields",
]
