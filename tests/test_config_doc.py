import importlib.util
import re
from pathlib import Path

import pytest
import yaml

from firestation_gateway import config

TOOL = Path(__file__).parent.parent / "tools" / "gen_config_doc.py"


@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location("gen_config_doc", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_doc_is_up_to_date(gen):
    # on failure: run 'make doc' and commit docs/configuration.md
    assert gen.generate() == gen.DOC_FILE.read_text(encoding="utf-8")


def test_help_page_is_up_to_date(gen):
    pytest.importorskip("markdown")
    # on failure: run 'make doc' and commit web/help/configuration.html
    html = gen.render_html(gen.generate())
    assert html == gen.HELP_FILE.read_text(encoding="utf-8")
    assert 'id="empfänger-typen"' in html
    assert "<table>" in html


def test_missing_text_is_detected(gen, tmp_path, monkeypatch):
    texts = yaml.safe_load(gen.TEXTS_FILE.read_text(encoding="utf-8"))
    del texts["consumers"]["tetracontrol"]["action"]["dest"]
    del texts["producers"]["genius"]["events"]["selftest"]
    texts_file = tmp_path / "texts.yaml"
    texts_file.write_text(yaml.safe_dump(texts), encoding="utf-8")
    monkeypatch.setattr(gen, "TEXTS_FILE", texts_file)

    with pytest.raises(gen.MissingTextError) as exc:
        gen.generate()
    assert exc.value.missing == [
        "producers.genius.events.selftest",
        "consumers.tetracontrol.action.dest",
    ]


def test_doc_example_is_valid(gen):
    template = gen.TEMPLATE_FILE.read_text(encoding="utf-8")
    examples = re.findall(r"```yaml\n(version: 2\n.*?)```", template, re.S)
    assert examples
    for example in examples:
        raw = yaml.load(example, Loader=config.ConfigLoader)
        config.validate(raw, {"tetracontrol_token": "x"})


def test_doc_asks_for_quotes_where_yaml_would_change_the_value(gen):
    # identifiers are rejected as numbers in the file; in the form they
    # are text anyway, so the hint is added only to the documentation
    doc = gen.generate()
    for row in ("| `dest` |", "| `ric` |", "| `address.zipcode` |"):
        line = next(line for line in doc.splitlines() if line.startswith(row))
        assert line.endswith("(in Anführungszeichen). |"), line
