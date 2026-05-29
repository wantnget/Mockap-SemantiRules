from __future__ import annotations

import os
import re
import sys
import json
import argparse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SEMANTIC_ID = "008"
MESSAGE_TYPE = "MT103"

FLOW_LOG = os.getenv("SEMANTIC_LOG_FLOW", "0").lower() in {
    "1", "true", "yes", "on"}


def flog(*a) -> None:
    if FLOW_LOG:
        print(f"[S{SEMANTIC_ID}]", *a, file=sys.stderr, flush=True)


def _default_flows_path() -> str:
    here = Path(__file__).resolve().parent
    for cand in (
        os.getenv("SEMANTIC_FLOWS_PATH"),
        str(here / "Config" / "Flows.json"),
        "/app/translators/002/Config/Flows.json",
    ):
        if cand and Path(cand).exists():
            return cand
    return str(here / "Config" / "Flows.json")


def _default_destiny() -> str:
    return os.getenv("SEMANTIC_DESTINY_DIR") or str(
        Path(__file__).resolve().parent / "destiny"
    )


def _find_mt_files(entry_dir: str) -> List[Path]:
    p = Path(entry_dir)
    if not p.exists():
        return []
    files: List[Path] = []
    for ext in ("*.mt103", "*.txt", "*.mt"):
        files.extend(p.glob(ext))
    return sorted(files)


def load_flows(flows_path: str, message_type: str) -> Optional[Dict[str, Any]]:
    if not Path(flows_path).exists():
        flog(f"Flows.json no encontrado: {flows_path}")
        return None
    with open(flows_path, "r", encoding="utf-8") as f:
        flows = json.load(f)
    for entry in flows:
        if entry.get("messageType") != message_type:
            continue
        for rule in entry.get("rules", []):
            for action in rule.get("actions", []):
                if action.get("action") == "semantic":
                    flog(
                        f"Accion semantic encontrada: semanticID={action.get('semanticID')}")
                    return action
    flog(f"No se encontro accion 'semantic' en Flows.json para {message_type}")
    return None


def parse_mt103(raw: str) -> Dict[str, str]:
    t = raw.replace("\r\n", "\n").replace("\r", "\n")
    m4 = re.search(r"\{4:\s*(.*?)-\s*\}", t, re.DOTALL)
    payload = m4.group(1) if m4 else t

    fields: Dict[str, str] = {}
    tags = list(re.finditer(r":([0-9A-Z]{2,3}[A-Z]?):", payload))
    positions = [(m.start(), m.group(1)) for m in tags]
    positions.append((len(payload), None))
    for i in range(len(positions) - 1):
        start, tag = positions[i]
        end, _ = positions[i + 1]
        start_real = payload.rfind(":" + tag + ":", 0, start + 5)
        if start_real == -1:
            start_real = start
        value = payload[start_real + len(tag) + 2: end].strip("\n")
        fields[tag] = value.strip()
    return fields


def _sem_eval_value(vs: Any, fields: Dict[str, str], value: str) -> Any:
    if isinstance(vs, (int, float)):
        return vs
    if isinstance(vs, str):
        return vs
    if "field" in vs:
        tag = str(vs["field"])
        return value if tag == "self" else fields.get(tag.upper(), "")
    if "literal" in vs:
        return str(vs["literal"])
    if "firstline" in vs:
        src = _sem_eval_value(vs["firstline"], fields, value)
        lines = str(src).splitlines()
        return lines[0] if lines else ""
    if "substr" in vs:
        conf = vs["substr"]
        src = _sem_eval_value(conf.get("of", {"field": "self"}), fields, value)
        s = str(src) if src is not None else ""
        start = int(conf.get("start", 0))
        length = conf.get("len", None)
        return s[start:] if length is None else s[start: start + int(length)]
    if "split" in vs:
        conf = vs["split"]
        src = _sem_eval_value(conf.get("of", {"field": "self"}), fields, value)
        parts = str(src).split(str(conf.get("by", "/")))
        idx = int(conf.get("index", 0))
        return parts[idx] if idx < len(parts) else ""
    if "int" in vs:
        inner = _sem_eval_value(vs["int"], fields, value)
        try:
            return int(str(inner).strip())
        except (ValueError, TypeError):
            return None
    if "len" in vs:
        src = _sem_eval_value(vs.get("of", {"field": "self"}), fields, value)
        return len(str(src))
    return str(vs)


def _sem_eval_cond(cond: Dict[str, Any], fields: Dict[str, str], value: str) -> bool:
    op = cond.get("op", "=")
    left = _sem_eval_value(cond.get("left", {"field": "self"}), fields, value)
    right_spec = cond.get("right", "")
    right = _sem_eval_value(right_spec, fields, value) if isinstance(
        right_spec, dict) else right_spec
    ls = str(left).strip()

    if op == "=":
        return ls == str(right).strip()
    if op == "!=":
        return ls != str(right).strip()
    if op == "in":
        opts = right if isinstance(right, list) else [
            s.strip() for s in str(right).split(",")]
        return ls in [str(o).strip() for o in opts]
    if op == "not in":
        opts = right if isinstance(right, list) else [
            s.strip() for s in str(right).split(",")]
        return ls not in [str(o).strip() for o in opts]
    if op == "contains":
        return str(right) in ls
    if op == "startswith":
        return ls.startswith(str(right))
    if op == "exists":
        return ls != ""
    if op in (">=", "<=", ">", "<"):
        try:
            lv = left if isinstance(left, (int, float)) else float(left)
            rv = right if isinstance(right, (int, float)) else float(right)
            return {">=": lv >= rv, "<=": lv <= rv, ">": lv > rv, "<": lv < rv}[op]
        except (ValueError, TypeError):
            return False
    return False


def _sem_eval_when(when: Any, fields: Dict[str, str], value: str) -> bool:
    if when == "true" or when is True:
        return True
    if when == "false" or when is False:
        return False
    if isinstance(when, str):
        try:
            return bool(eval(when, {"value": value, "fields": fields}))  # noqa: S307
        except Exception:
            return True
    has_all = "all" in when
    has_any = "any" in when
    all_ok = all(_sem_eval_cond(c, fields, value) for c in when.get("all", []))
    any_ok = any(_sem_eval_cond(c, fields, value) for c in when.get("any", []))
    if has_all and has_any:
        return all_ok and any_ok
    return any_ok if has_any else all_ok


def _sem_eval_check(check: Dict[str, Any], fields: Dict[str, str], value: str) -> Tuple[bool, str]:
    if "all" in check:
        for sub in check["all"]:
            ok, err = _sem_eval_check(sub, fields, value)
            if not ok:
                return False, err
        return True, ""

    if "any" in check:
        errors = []
        for sub in check["any"]:
            ok, err = _sem_eval_check(sub, fields, value)
            if ok:
                return True, ""
            errors.append(err)
        return False, " | ".join(errors)

    op = check.get("op", "")
    target = _sem_eval_value(check.get("of", check.get(
        "left", {"field": "self"})), fields, value)
    ts = str(target).strip()

    if op == "in":
        opts = [str(v).strip() for v in check.get("values", [])]
        ok = ts in opts
        return ok, ("" if ok else f"'{ts}' no esta en {opts}")

    if op == "not in":
        opts = [str(v).strip() for v in check.get("values", [])]
        ok = ts not in opts
        return ok, ("" if ok else f"'{ts}' no debe estar en {opts}")

    if op in ("=", "!=", ">=", "<=", ">", "<"):
        right_spec = check.get("right", "")
        right = _sem_eval_value(right_spec, fields, value) if isinstance(
            right_spec, dict) else right_spec
        try:
            lv = target if isinstance(target, (int, float)) else float(target)
            rv = right if isinstance(right, (int, float)) else float(right)
            ok = {"=": lv == rv, "!=": lv != rv, ">=": lv >= rv,
                  "<=": lv <= rv, ">": lv > rv, "<": lv < rv}[op]
        except (ValueError, TypeError):
            ok = str(target).strip() == str(right).strip() if op == "=" else str(
                target).strip() != str(right).strip()
        return ok, ("" if ok else f"'{target}' {op} '{right}' no se cumple")

    if op == "range":
        mn, mx = check.get("min", 0), check.get("max", 9999)
        try:
            v = int(ts)
            ok = mn <= v <= mx
            return ok, ("" if ok else f"{ts} fuera de rango [{mn},{mx}]")
        except (ValueError, TypeError):
            return False, f"'{ts}' no es entero valido"

    if op == "exists":
        ok = ts != ""
        return ok, ("" if ok else "campo vacio")

    if op == "contains":
        right = str(check.get("right", ""))
        ok = right in ts
        return ok, ("" if ok else f"'{ts}' no contiene '{right}'")

    if op == "startswith":
        right = str(check.get("right", ""))
        ok = ts.startswith(right)
        return ok, ("" if ok else f"'{ts}' no empieza con '{right}'")

    if op == "regex":
        pattern = str(check.get("pattern", ""))
        try:
            ok = bool(re.match(pattern, ts))
            return ok, ("" if ok else f"'{ts}' no coincide con '{pattern}'")
        except re.error as exc:
            return False, f"patron invalido: {exc}"

    if op == "isdigit":
        ok = ts.replace(",", "").isdigit()
        return ok, ("" if ok else f"'{ts}' no es numerico")

    return False, f"operacion desconocida: '{op}'"


def run_semantic(
    mt_fields: Dict[str, str],
    spec: Dict[str, Any],
    input_name: str,
    message_type: str = MESSAGE_TYPE,
) -> Dict[str, Any]:
    results = []
    all_ok = True

    for field_tag, field_def in spec.items():
        value = mt_fields.get(field_tag)
        if value is None:
            continue
        for idx, rule in enumerate(field_def.get("rules", []), start=1):
            when = rule.get("when", "true")
            if not _sem_eval_when(when, mt_fields, value):
                continue
            cumple, err = _sem_eval_check(
                rule.get("check", {}), mt_fields, value)
            status = "CUMPLE" if cumple else "NO CUMPLE"
            if not cumple:
                all_ok = False
            entry: Dict[str, Any] = {
                "field": field_tag,
                "rule": idx,
                "status": status,
                "when": str(when) if isinstance(when, str) else "condition",
            }
            if err:
                entry["error"] = err
            results.append(entry)
            flog(f"Campo {field_tag} REGLA{idx}: {status}")

    return {
        "messageType": message_type,
        "semanticID": SEMANTIC_ID,
        "input": input_name,
        "ok": all_ok,
        "results": results,
    }


def _write_json_report(
    report: Dict[str, Any],
    destiny_dir: str,
    stem: str,
    message_type: str = MESSAGE_TYPE,
) -> Path:
    out = Path(destiny_dir) / f"{stem}_semantic{SEMANTIC_ID}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        f"messageType:{message_type}": {
            "semanticID": report["semanticID"],
            "input": report["input"],
            "ok": report["ok"],
            "rule_total": report["ok"],
            "results": report["results"],
        }
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    return out


def _write_xml_report(report: Dict[str, Any], destiny_dir: str, stem: str) -> Path:
    out = Path(destiny_dir) / f"{stem}_semantic{SEMANTIC_ID}.xml"
    out.parent.mkdir(parents=True, exist_ok=True)
    root = ET.Element("SemanticReport")
    root.set("messageType", report["messageType"])
    root.set("semanticID", report["semanticID"])
    root.set("input", report["input"])
    root.set("ok", str(report["ok"]).lower())
    for r in report["results"]:
        item = ET.SubElement(root, "Rule")
        item.set("field", r["field"])
        item.set("rule", str(r["rule"]))
        item.set("status", r["status"])
        item.set("when", r.get("when", ""))
        if "error" in r:
            item.set("error", r["error"])
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(str(out), encoding="utf-8", xml_declaration=True)
    return out


def _render_text(report: Dict[str, Any]) -> str:
    lines = [f"{report['messageType']}:"]
    for r in report["results"]:
        lines.append(f"  {r['field']:<6} REGLA{r['rule']} {r['status']}")
    return "\n".join(lines)


def process_message(
    mt_path: Path,
    flows_path: str,
    destiny_dir: str,
    message_type: str = MESSAGE_TYPE,
) -> bool:
    flog("Procesando", mt_path)
    flow_action = load_flows(flows_path, message_type)
    if flow_action is None:
        print(
            f"[semantic{SEMANTIC_ID}] ADVERTENCIA: No se encontro accion 'semantic' "
            f"en Flows.json para {message_type}. Continuando.",
            file=sys.stderr,
        )
    raw = mt_path.read_text(encoding="utf-8", errors="replace")
    mt_fields = parse_mt103(raw)
    flog(f"Campos parseados del {message_type}: {list(mt_fields.keys())}")
    report = run_semantic(mt_fields, semantic_spec, mt_path.name, message_type)
    stem = mt_path.stem
    json_out = _write_json_report(report, destiny_dir, stem, message_type)
    xml_out = _write_xml_report(report, destiny_dir, stem)
    print(_render_text(report))
    print(f"\n[semantic{SEMANTIC_ID}] ok={report['ok']}")
    print(f"  JSON -> {json_out}")
    print(f"  XML  -> {xml_out}")
    if not report["ok"] and flow_action and flow_action.get("onFailureCallBack") == "notifyFailure":
        flog("onFailureCallBack: notifyFailure activado")
    return report["ok"]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"Evaluacion de reglas semanticas {MESSAGE_TYPE} (semanticID {SEMANTIC_ID})."
    )
    parser.add_argument("input_file", nargs="?",
                        help="Archivo MT103 a evaluar.")
    parser.add_argument("--flows", help="Ruta a Flows.json.")
    parser.add_argument("--out", help="Carpeta de salida del reporte.")
    args = parser.parse_args(argv)

    flows_path = args.flows or _default_flows_path()
    destiny_dir = args.out or _default_destiny()
    message_type = os.getenv("SEMANTIC_MSG_TYPE") or MESSAGE_TYPE

    if args.input_file:
        files = [Path(args.input_file)]
    elif os.getenv("SEMANTIC_SINGLE_INPUT"):
        files = [Path(os.getenv("SEMANTIC_SINGLE_INPUT"))]
    else:
        entry = os.getenv("SEMANTIC_ENTRY_DIR") or str(
            Path(__file__).resolve().parent / "entry"
        )
        files = _find_mt_files(entry)

    files = [f for f in files if f.exists()]
    if not files:
        print("No se encontraron archivos de entrada.", file=sys.stderr)
        return 2

    all_ok = True
    for f in files:
        try:
            ok = process_message(f, flows_path, destiny_dir, message_type)
            all_ok = all_ok and ok
        except Exception as exc:
            print(f"ERROR procesando {f}: {exc}", file=sys.stderr, flush=True)
            all_ok = False

    return 0 if all_ok else 1


semantic_spec: Dict[str, Any] = {

    "13C": {
        "rules": [
            {
                "when": "true",
                "check": {
                    "op": "in",
                    "of": {"split": {"of": {"field": "self"}, "by": "/", "index": 1}},
                    "values": ["CLSTIME", "RNCTIME", "SNDTIME"],
                }
            },
            {
                "when": "true",
                "check": {
                    "op": "in",
                    "of": {"substr": {"of": {"field": "self"}, "start": 13, "len": 1}},
                    "values": ["+", "-"],
                }
            },
            {
                "when": "true",
                "check": {
                    "all": [
                        {
                            "op": "range",
                            "of": {"int": {"substr": {"of": {"split": {"of": {"field": "self"}, "by": "/", "index": 2}}, "start": 0, "len": 2}}},
                            "min": 0, "max": 23,
                        },
                        {
                            "op": "range",
                            "of": {"int": {"substr": {"of": {"split": {"of": {"field": "self"}, "by": "/", "index": 2}}, "start": 2, "len": 2}}},
                            "min": 0, "max": 59,
                        },
                    ]
                }
            },
            {
                "when": "true",
                "check": {
                    "all": [
                        {
                            "op": "range",
                            "of": {"int": {"substr": {"of": {"split": {"of": {"field": "self"}, "by": "/", "index": 2}}, "start": 5, "len": 2}}},
                            "min": 0, "max": 13,
                        },
                        {
                            "op": "range",
                            "of": {"int": {"substr": {"of": {"split": {"of": {"field": "self"}, "by": "/", "index": 2}}, "start": 7, "len": 2}}},
                            "min": 0, "max": 59,
                        },
                    ]
                }
            },
        ]
    },

    "23B": {
        "rules": [
            {
                "when": "true",
                "check": {"op": "in", "values": ["CRED", "CRTS", "SPAY", "SPRI", "SSTD"]}
            }
        ]
    },

    "23E": {
        "rules": [
            {
                "when": "true",
                "check": {
                    "op": "in",
                    "of": {"split": {"of": {"field": "self"}, "by": "/", "index": 0}},
                    "values": ["CHQB", "CORT", "HOLD", "INTC", "PHOB", "PHOI", "PHON",
                               "REPA", "SDVA", "TELB", "TELE", "TELI"],
                }
            },
            {
                "when": {"all": [{"op": "contains", "left": {"field": "self"}, "right": "/"}]},
                "check": {
                    "op": "in",
                    "of": {"split": {"of": {"field": "self"}, "by": "/", "index": 0}},
                    "values": ["PHON", "PHOB", "PHOI", "TELE", "TELB", "TELI", "HOLD", "REPA"],
                }
            },
        ]
    },

    "32A": {
        "rules": [
            {
                "when": "true",
                "check": {
                    "op": "regex",
                    "of": {"substr": {"of": {"field": "self"}, "start": 0, "len": 6}},
                    "pattern": r"^\d{6}$",
                }
            },
            {
                "when": "true",
                "check": {
                    "op": "not in",
                    "of": {"substr": {"of": {"field": "self"}, "start": 6, "len": 3}},
                    "values": ["XAU", "XAG", "XPD", "XPT"],
                }
            },
            {
                "when": "true",
                "check": {
                    "op": "contains",
                    "of": {"substr": {"of": {"field": "self"}, "start": 9}},
                    "right": ",",
                }
            },
            {
                "when": "true",
                "check": {
                    "op": ">=",
                    "left": {
                        "int": {
                            "split": {
                                "of": {"substr": {"of": {"field": "self"}, "start": 9}},
                                "by": ",",
                                "index": 0,
                            }
                        }
                    },
                    "right": 1,
                }
            },
        ]
    },

    "33B": {
        "rules": [
            {
                "when": "true",
                "check": {"op": "contains", "right": ","}
            },
            {
                "when": "true",
                "check": {
                    "op": ">=",
                    "left": {
                        "int": {
                            "split": {"of": {"substr": {"of": {"field": "self"}, "start": 3}}, "by": ",", "index": 0}
                        }
                    },
                    "right": 1,
                }
            },
        ]
    },

    "36": {
        "rules": [
          {
              "when": "true",
              "check": {"op": "contains", "right": ","}
          },
            {
              "when": "true",
              "check": {
                  "op": ">=",
                  "left": {"len": {"of": {"split": {"of": {"field": "self"}, "by": ",", "index": 0}}}},
                  "right": 1,
              }
          },
        ]
    },

    "51A": {
        "rules": [
            {
                "when": {"all": [{"op": "=", "left": {"field": "transmissionChannel"}, "right": "FileAct"}]},
                "check": {"op": "exists"}
            }
        ]
    },

    "56D": {
        "rules": [
            {
                "when": {"all": [{"op": "startswith", "left": {"firstline": {"field": "self"}}, "right": "//"}]},
                "check": {
                    "op": "in",
                    "of": {"substr": {"of": {"firstline": {"field": "self"}}, "start": 2, "len": 2}},
                    "values": ["AT", "AU", "BL", "CC", "CH", "CN", "CP", "ES", "FW",
                               "GR", "HK", "IE", "IN", "IT", "NZ", "PL", "PT", "RT",
                               "RU", "SC", "SW"],
                }
            }
        ]
    },

    "57A": {
        "rules": [
            {
                "when": {"all": [{"op": "startswith", "left": {"field": "self"}, "right": "//"}]},
                "check": {
                    "op": "in",
                    "of": {"substr": {"of": {"firstline": {"field": "self"}}, "start": 2, "len": 2}},
                    "values": ["AT", "AU", "BL", "CC", "CN", "ES", "FW", "GR",
                               "HK", "IE", "IN", "IT", "NZ", "PL", "PT", "RT", "SC", "ZA"],
                }
            }
        ]
    },

    "71A": {
        "rules": [
            {
                "when": "true",
                "check": {"op": "in", "values": ["BEN", "OUR", "SHA"]}
            }
        ]
    },

    "71F": {
        "rules": [
            {
                "when": "true",
                "check": {
                    "op": "regex",
                    "of": {"substr": {"of": {"field": "self"}, "start": 0, "len": 3}},
                    "pattern": r"^[A-Z]{3}$",
                }
            },
            {
                "when": "true",
                "check": {"op": "contains", "right": ","}
            },
        ]
    },

    "71G": {
        "rules": [
            {
                "when": "true",
                "check": {
                    "op": "regex",
                    "of": {"substr": {"of": {"field": "self"}, "start": 0, "len": 3}},
                    "pattern": r"^[A-Z]{3}$",
                }
            },
            {
                "when": {
                    "all": [
                        {"op": "exists", "left": {"field": "71F"}},
                        {"op": "exists", "left": {"field": "71G"}},
                    ]
                },
                "check": {
                    "op": "=",
                    "left": {"substr": {"of": {"field": "71F"}, "start": 0, "len": 3}},
                    "right": {"substr": {"of": {"field": "71G"}, "start": 0, "len": 3}},
                }
            },
        ]
    },

    "72": {
        "rules": [
          {
              "when": "true",
              "check": {"op": "regex", "pattern": r"^/[A-Z0-9]{4}/"}
          }
        ]
    },

}


if __name__ == "__main__":
    raise SystemExit(main())
