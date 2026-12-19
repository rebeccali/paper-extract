"""Run Marker once per PDF and keep both renderings: paginated Markdown (page text) and JSON (blocks and boxes)."""
import json
import os
import shutil

MODES = ("balanced", "fast")


def check_mode(mode):
    """Fail early, with a fix, when balanced mode can't start its local model server."""
    if mode not in MODES:
        raise SystemExit(f"unknown mode {mode!r}; choose one of {', '.join(MODES)}")
    if mode == "balanced" and not shutil.which("llama-server"):
        raise SystemExit("balanced mode needs llama-server from llama.cpp on PATH "
                         "(macOS: brew install llama.cpp). Or run with --mode fast.")


class MarkerRunner:
    """Loads Marker's models once; call it with a PDF path to get (markdown, json_dict)."""

    def __init__(self, mode):
        check_mode(mode)
        os.environ.setdefault("GRPC_VERBOSITY", "ERROR")
        from marker.config.parser import ConfigParser
        from marker.converters.pdf import PdfConverter
        from marker.models import create_model_dict

        self.mode = mode
        # fast: Marker's small in-process models only. balanced: also starts a local llama-server
        # running the Surya VLM for tables, math and scanned pages.
        models = create_model_dict(load_indra=True, no_server=(mode == "fast"))
        parser = ConfigParser({"mode": mode, "paginate_output": True, "output_format": "markdown",
                               "disable_image_extraction": True, "disable_tqdm": True})
        self.converter = PdfConverter(config=parser.generate_config_dict(), artifact_dict=models,
                                      processor_list=None, renderer=parser.get_renderer(), llm_service=None)

    def __call__(self, pdf_path):
        from marker.renderers.json import JSONRenderer
        from marker.renderers.markdown import MarkdownRenderer

        document = self.converter.build_document(str(pdf_path))  # the slow part; render it twice
        as_json = self.converter.resolve_dependencies(JSONRenderer)(document)
        as_md = self.converter.resolve_dependencies(MarkdownRenderer)(document)
        return as_md.markdown, json.loads(as_json.model_dump_json(exclude={"metadata"}))


def marker_version():
    try:
        from importlib.metadata import version
        return version("marker-pdf")
    except Exception:
        return "unknown"
