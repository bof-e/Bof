"""
Praxis v0.3 - Agents Package

Implements the Agent registry from §9:
- Understanding Agent
- Planning Agent
- Data Analysis Agent
- Document Agent
- Presentation Agent
- Research Agent
- Validation Agent
- Error Recovery Agent

Each Agent is responsible for a specific step type and uses appropriate Tools.

Contract (used by src/services/execution_engine.py):
    agent.execute(context: dict) -> dict with keys:
        status: "success" | "failed"
        summary: str (human-readable, stored in Execution.logs)
        error: str, present when status == "failed"
        artifacts: list of dicts, present when status == "success":
            {"role": str, "kind": ArtifactKind value, "format": str,
             "file_path": local path written by the agent, "metadata": dict}
        extra: optional dict of step-specific data the engine may act on
               (currently only used by ValidationAgent to report verdict/score)

`context` always contains: task_id, task_type, title, raw_request, objective,
domain, data_sources, hard_constraints, soft_preferences, work_dir, step,
previous_outputs (dict keyed by "role" -> {file_path, metadata, artifact_id}),
strategy, db (a live SQLAlchemy session — only ValidationAgent/ErrorRecoveryAgent
use it; the data/document/presentation agents are pure file-in/file-out and do
not touch the database, which keeps them safe to later move into an isolated
sandbox per §9/Phase 3 without changing their interface).
"""

from typing import Dict, List, Optional, Any
from abc import ABC, abstractmethod
import json
import os
import re
import unicodedata
from datetime import datetime

import pandas as pd


class BaseAgent(ABC):
    """Base class for all Praxis agents"""

    name: str = "BaseAgent"
    description: str = "Base agent"

    @abstractmethod
    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the agent's step. See module docstring for the contract."""
        pass

    def get_capabilities(self) -> List[str]:
        """Return list of capabilities this agent provides"""
        return []


# ============================================================================
# UNDERSTANDING AGENT
# ============================================================================

class UnderstandingAgent(BaseAgent):
    """
    §9 - Understanding Agent

    Responsibilities:
    - Reformulate user request
    - Calculate readiness score
    - Identify missing information

    MVP note: reformulation is a deterministic heuristic, not an LLM call
    (no LLM is wired into Praxis yet - see docs/REFONTE_v0.4.md). The
    dimension assessment below is at least grounded in real signals
    (presence of data sources, length of the request, declared constraints)
    rather than fixed placeholder numbers.
    """

    name = "UnderstandingAgent"
    description = "Reformulates requests and assesses readiness signals"

    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        raw_request = context.get("raw_request", "") or ""

        summary = f"Reformulation (heuristique): {raw_request[:180]}"
        result = {
            "status": "success",
            "summary": summary,
            "artifacts": [],
            "extra": {
                "reformulated_request": summary,
                "readiness_signals": self._assess_dimensions(context),
            },
        }
        return result

    def _assess_dimensions(self, context: Dict) -> Dict[str, float]:
        """Grounded (not LLM-based) heuristic signals - useful as a
        starting point for the user-facing readiness sliders, not a
        replacement for them."""
        raw_request = context.get("raw_request", "") or ""
        data_sources = context.get("data_sources", []) or []
        objective = context.get("objective", "") or ""

        return {
            "objectif": 0.8 if objective else (0.5 if len(raw_request) > 40 else 0.3),
            "contexte": min(1.0, len(raw_request) / 300),
            "donnees": 0.9 if data_sources else 0.2,
            "livrables": 0.6,
        }

    def get_capabilities(self) -> List[str]:
        return ["request_reformulation", "readiness_assessment", "gap_identification"]


# ============================================================================
# PLANNING AGENT
# ============================================================================

class PlanningAgent(BaseAgent):
    """
    §9 - Planning Agent (execution-time role: mostly used when a step
    explicitly needs re-planning; the initial Plan is created by
    TaskService.propose_plan before execution starts).
    """

    name = "PlanningAgent"
    description = "Creates or adjusts execution plans"

    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "status": "success",
            "summary": "Plan déjà validé par l'utilisateur avant l'exécution — aucune replanification nécessaire.",
            "artifacts": [],
        }

    def get_capabilities(self) -> List[str]:
        return ["plan_generation", "autonomy_proposal", "dependency_mapping"]


# ============================================================================
# DATA ANALYSIS AGENT
# ============================================================================

def _normalize(text: str) -> str:
    """lowercase, strip accents/whitespace - for tolerant header/sheet matching"""
    if text is None:
        return ""
    text = str(text).strip().lower()
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text


def _find_sheet(sheet_names: List[str], keywords: List[str]) -> Optional[str]:
    for name in sheet_names:
        norm = _normalize(name)
        if any(kw in norm for kw in keywords):
            return name
    return None


class DataAnalysisAgent(BaseAgent):
    """
    §9 - Data Analysis Agent

    Responsibilities (Phase 2 target - now implemented):
    - Read a raw-data Excel workbook (raw data sheet + optional dictionary
      sheet defining validation rules + optional field-notes sheet)
    - Detect anomalies: duplicate rows and out-of-range / disallowed values
    - Apply a cleaning strategy (Strategy B by default: recode invalid cells
      to NA and drop exact duplicates, sample otherwise preserved; Strategy A
      available: drop any row touched by an anomaly)
    - Produce a cleaned dataset, a structured audit trail (for the "Limites"
      section and Audit_Trail deliverable) and a descriptive-stats summary
      the Document/Presentation agents consume

    Tools used: pandas, openpyxl (both already in requirements.txt).
    """

    name = "DataAnalysisAgent"
    description = "Cleans and analyzes tabular data with a traceable audit trail"

    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        step_type = _normalize((context.get("step") or {}).get("type", ""))
        previous_outputs = context.get("previous_outputs", {}) or {}

        # If cleaning already happened earlier in this same run (e.g. the
        # plan has both a "nettoyage" and a separate "analyse" step), the
        # second call just confirms/reuses the existing outputs instead of
        # redoing the work.
        if step_type in ("analyse", "statistique") and "stats_summary" in previous_outputs:
            return {
                "status": "success",
                "summary": "Résultats de nettoyage/analyse déjà disponibles - réutilisation sans recalcul.",
                "artifacts": [],
            }

        data_sources = context.get("data_sources") or []
        if not data_sources:
            return {
                "status": "failed",
                "error": "no_data_source",
                "summary": "Aucune source de données n'est associée à cette tâche.",
            }

        source_path = data_sources[0].get("path") if isinstance(data_sources[0], dict) else data_sources[0]
        if not source_path or not os.path.exists(source_path):
            return {
                "status": "failed",
                "error": "data_source_unreadable",
                "summary": f"Fichier de données introuvable: {source_path}",
            }

        try:
            xls = pd.ExcelFile(source_path)
        except Exception as e:
            return {
                "status": "failed",
                "error": "data_source_unreadable",
                "summary": f"Impossible de lire le classeur Excel: {e}",
            }

        sheet_names = xls.sheet_names
        raw_sheet = _find_sheet(sheet_names, ["brut", "raw", "data", "donnee"]) or sheet_names[0]
        dict_sheet = _find_sheet(sheet_names, ["dictionnaire", "dictionary", "dict"])
        notes_sheet = _find_sheet(sheet_names, ["note", "terrain", "field"])

        df = xls.parse(raw_sheet)
        df.columns = [str(c) for c in df.columns]

        rules = self._parse_dictionary(xls, dict_sheet) if dict_sheet else {}
        field_notes = self._parse_notes(xls, notes_sheet) if notes_sheet else []

        id_col = next((c for c in df.columns if "id" in _normalize(c)), None)

        strategy = context.get("strategy") or "B"
        cleaned_df, audit_trail = self._clean(df, rules, id_col, strategy)

        stats_summary = self._describe(cleaned_df)

        work_dir = context["work_dir"]
        os.makedirs(work_dir, exist_ok=True)

        cleaned_path = os.path.join(work_dir, "base_apuree.xlsx")
        with pd.ExcelWriter(cleaned_path, engine="openpyxl") as writer:
            cleaned_df.to_excel(writer, sheet_name="Donnees_Apurees", index=False)
            pd.DataFrame(audit_trail).to_excel(writer, sheet_name="Journal_Anomalies", index=False)

        audit_path = os.path.join(work_dir, "audit_trail.json")
        with open(audit_path, "w", encoding="utf-8") as f:
            json.dump({
                "strategy": strategy,
                "source_file": os.path.basename(source_path),
                "n_rows_raw": int(len(df)),
                "n_rows_cleaned": int(len(cleaned_df)),
                "n_anomalies": len(audit_trail),
                "field_notes": field_notes,
                "anomalies": audit_trail,
            }, f, ensure_ascii=False, indent=2, default=str)

        stats_path = os.path.join(work_dir, "stats_summary.json")
        with open(stats_path, "w", encoding="utf-8") as f:
            json.dump(stats_summary, f, ensure_ascii=False, indent=2, default=str)

        summary = (
            f"{len(df)} lignes lues, {len(cleaned_df)} conservées après nettoyage "
            f"({len(audit_trail)} anomalies traitées selon la stratégie {strategy})."
        )

        return {
            "status": "success",
            "summary": summary,
            "artifacts": [
                {
                    "role": "cleaned_data",
                    "kind": "processed_data",
                    "format": "xlsx",
                    "file_path": cleaned_path,
                    "metadata": {
                        "n_rows_raw": int(len(df)),
                        "n_rows_cleaned": int(len(cleaned_df)),
                        "n_anomalies": len(audit_trail),
                        "strategy": strategy,
                    },
                },
                {
                    "role": "audit_trail",
                    "kind": "analysis",
                    "format": "json",
                    "file_path": audit_path,
                    "metadata": {"subtype": "audit_trail"},
                },
                {
                    "role": "stats_summary",
                    "kind": "analysis",
                    "format": "json",
                    "file_path": stats_path,
                    "metadata": {"subtype": "stats_summary"},
                },
            ],
        }

    # ------------------------------------------------------------------
    def _parse_dictionary(self, xls: pd.ExcelFile, dict_sheet: str) -> Dict[str, Dict]:
        """Dictionary sheet expected columns (tolerant to naming/order):
        variable, type (numeric/text/date), min, max, allowed_values
        (comma-separated). Missing columns degrade gracefully - a rule
        just won't be checked."""
        try:
            dict_df = xls.parse(dict_sheet)
        except Exception:
            return {}

        colmap = {_normalize(c): c for c in dict_df.columns}
        var_col = colmap.get("variable") or colmap.get("champ") or colmap.get("nom_variable")
        if not var_col:
            return {}

        rules = {}
        for _, row in dict_df.iterrows():
            var = row.get(var_col)
            if pd.isna(var):
                continue
            var = str(var).strip()
            rule = {}
            type_col = colmap.get("type")
            if type_col and not pd.isna(row.get(type_col)):
                rule["type"] = _normalize(row.get(type_col))
            min_col = colmap.get("min") or colmap.get("minimum") or colmap.get("valeur_min")
            if min_col and not pd.isna(row.get(min_col)):
                rule["min"] = row.get(min_col)
            max_col = colmap.get("max") or colmap.get("maximum") or colmap.get("valeur_max")
            if max_col and not pd.isna(row.get(max_col)):
                rule["max"] = row.get(max_col)
            allowed_col = colmap.get("allowed_values") or colmap.get("valeurs_autorisees") or colmap.get("modalites")
            if allowed_col and not pd.isna(row.get(allowed_col)):
                rule["allowed_values"] = [v.strip() for v in str(row.get(allowed_col)).split(",")]
            if rule:
                rules[var] = rule
        return rules

    def _parse_notes(self, xls: pd.ExcelFile, notes_sheet: str) -> List[str]:
        """Extract free-text field notes. Prefers a column whose header
        looks like a note/comment column; falls back to any column with
        long-ish text values (skips short id-like columns such as
        'menage'/'id_menage' which aren't notes themselves)."""
        try:
            notes_df = xls.parse(notes_sheet)
        except Exception:
            return []

        note_cols = [c for c in notes_df.columns if any(
            kw in _normalize(c) for kw in ("note", "remarque", "commentaire", "observation")
        )]
        candidate_cols = note_cols or list(notes_df.columns)

        notes = []
        for col in candidate_cols:
            for val in notes_df[col].dropna().tolist():
                text = str(val).strip()
                # A real note reads as a sentence, not a short code/id
                if len(text) > 15 and " " in text:
                    notes.append(text)
        return notes[:50]

    def _clean(self, df: pd.DataFrame, rules: Dict[str, Dict], id_col: Optional[str], strategy: str):
        df = df.copy()
        audit: List[Dict] = []
        flagged_rows = set()

        # 1) out-of-range / disallowed values per dictionary rule
        for var, rule in rules.items():
            if var not in df.columns:
                continue
            for idx, value in df[var].items():
                if pd.isna(value):
                    continue
                is_anomaly = False
                reason = None
                if "min" in rule or "max" in rule:
                    try:
                        numeric_value = float(value)
                        if "min" in rule and numeric_value < float(rule["min"]):
                            is_anomaly, reason = True, f"< min ({rule['min']})"
                        elif "max" in rule and numeric_value > float(rule["max"]):
                            is_anomaly, reason = True, f"> max ({rule['max']})"
                    except (ValueError, TypeError):
                        pass
                if not is_anomaly and "allowed_values" in rule:
                    if str(value).strip() not in rule["allowed_values"]:
                        is_anomaly, reason = True, "valeur hors liste autorisée"

                if is_anomaly:
                    row_id = df.at[idx, id_col] if id_col else idx
                    audit.append({
                        "row_id": row_id,
                        "variable": var,
                        "original_value": value,
                        "reason": reason,
                        "action": "excluded_row" if strategy == "A" else "recoded_to_na",
                    })
                    if strategy == "A":
                        flagged_rows.add(idx)
                    else:
                        df.at[idx, var] = None

        # 2) duplicates
        dup_subset = [id_col] if id_col else list(df.columns)
        is_dup = df.duplicated(subset=dup_subset, keep="first")
        for idx in df[is_dup].index:
            row_id = df.at[idx, id_col] if id_col else idx
            audit.append({
                "row_id": row_id,
                "variable": id_col or "(ligne complète)",
                "original_value": df.at[idx, id_col] if id_col else None,
                "reason": "doublon",
                "action": "excluded_duplicate",
            })
            flagged_rows.add(idx)

        if flagged_rows:
            df = df.drop(index=list(flagged_rows))

        return df.reset_index(drop=True), audit

    def _describe(self, df: pd.DataFrame) -> Dict[str, Any]:
        summary = {"n_observations": int(len(df)), "variables": {}}
        for col in df.columns:
            series = df[col]
            if pd.api.types.is_numeric_dtype(series):
                summary["variables"][col] = {
                    "type": "numeric",
                    "n_valid": int(series.notna().sum()),
                    "n_missing": int(series.isna().sum()),
                    "mean": round(float(series.mean()), 2) if series.notna().any() else None,
                    "min": round(float(series.min()), 2) if series.notna().any() else None,
                    "max": round(float(series.max()), 2) if series.notna().any() else None,
                }
            else:
                top = series.dropna().astype(str).value_counts().head(5).to_dict()
                summary["variables"][col] = {
                    "type": "categorical",
                    "n_valid": int(series.notna().sum()),
                    "n_missing": int(series.isna().sum()),
                    "top_values": top,
                }
        return summary

    def get_capabilities(self) -> List[str]:
        return ["data_cleaning", "anomaly_detection", "descriptive_statistics"]


# ============================================================================
# DOCUMENT AGENT
# ============================================================================

class DocumentAgent(BaseAgent):
    """
    §9 - Document Agent

    Responsibilities: write and format the report as a real .docx, pulling
    numbers and anomaly details from the Data Analysis Agent's outputs so
    every figure in the "Résultats" / "Limites" sections traces back to
    audit_trail.json / stats_summary.json (§6.4 - Sources et Evidence).

    Tools used: python-docx.
    """

    name = "DocumentAgent"
    description = "Writes the evaluation report as a Word document"

    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        from docx import Document
        from docx.shared import Pt

        previous_outputs = context.get("previous_outputs", {}) or {}
        stats = self._load_json(previous_outputs.get("stats_summary"))
        audit = self._load_json(previous_outputs.get("audit_trail"))

        doc = Document()
        title = context.get("title") or "Rapport"
        doc.add_heading(title, level=0)

        doc.add_heading("Résumé exécutif", level=1)
        if stats:
            doc.add_paragraph(
                f"Cette analyse porte sur {stats.get('n_observations', 'N/A')} observations. "
                f"{(audit or {}).get('n_anomalies', 0)} anomalies ont été détectées et traitées "
                f"selon la stratégie {(audit or {}).get('strategy', 'B')} "
                "(recodage en valeur manquante, échantillon préservé sauf doublons exclus)."
            )
        else:
            doc.add_paragraph(context.get("raw_request", "") or context.get("objective", ""))

        doc.add_heading("Méthodologie", level=1)
        doc.add_paragraph(
            "Les données brutes ont été validées automatiquement contre le dictionnaire de "
            "variables (bornes min/max, modalités autorisées) et contrôlées pour les doublons. "
            "Les valeurs hors normes ont été recodées en valeur manquante afin de préserver la "
            "taille de l'échantillon ; les lignes strictement dupliquées ont été exclues."
        )

        doc.add_heading("Résultats", level=1)
        if stats and stats.get("variables"):
            table = doc.add_table(rows=1, cols=4)
            table.style = "Light Grid Accent 1"
            hdr = table.rows[0].cells
            hdr[0].text, hdr[1].text, hdr[2].text, hdr[3].text = "Variable", "Type", "N valides", "Résumé"
            for var, info in stats["variables"].items():
                row = table.add_row().cells
                row[0].text = str(var)
                row[1].text = info.get("type", "")
                row[2].text = str(info.get("n_valid", ""))
                if info.get("type") == "numeric":
                    row[3].text = f"moyenne={info.get('mean')}, min={info.get('min')}, max={info.get('max')}"
                else:
                    top = info.get("top_values", {})
                    row[3].text = ", ".join(f"{k}: {v}" for k, v in list(top.items())[:3])
        else:
            doc.add_paragraph("Aucune statistique disponible (étape d'analyse des données non exécutée).")

        doc.add_heading("Limites", level=1)
        if audit and audit.get("anomalies"):
            doc.add_paragraph(
                f"{audit.get('n_anomalies', 0)} anomalies ont été identifiées sur "
                f"{audit.get('n_rows_raw', '?')} lignes brutes ({audit.get('n_rows_cleaned', '?')} "
                "lignes conservées). Détail des cas les plus significatifs :"
            )
            for item in audit["anomalies"][:15]:
                doc.add_paragraph(
                    f"• Ligne {item.get('row_id')} — {item.get('variable')} : "
                    f"{item.get('reason')} → {item.get('action')}",
                    style="List Bullet",
                )
            if audit.get("field_notes"):
                doc.add_paragraph("Notes de terrain associées :")
                for note in audit["field_notes"][:10]:
                    doc.add_paragraph(f"• {note}", style="List Bullet")
        else:
            doc.add_paragraph("Aucune anomalie de données recensée.")

        doc.add_heading("Conclusion", level=1)
        doc.add_paragraph(
            context.get("objective")
            or "Les résultats ci-dessus répondent à la demande initiale ; voir les artefacts "
               "de données pour la traçabilité complète (base apurée, journal des anomalies)."
        )

        work_dir = context["work_dir"]
        os.makedirs(work_dir, exist_ok=True)
        out_path = os.path.join(work_dir, "rapport.docx")
        doc.save(out_path)

        word_count = sum(len(p.text.split()) for p in doc.paragraphs)

        return {
            "status": "success",
            "summary": f"Rapport DOCX généré ({word_count} mots environ).",
            "artifacts": [
                {
                    "role": "report_docx",
                    "kind": "draft",
                    "format": "docx",
                    "file_path": out_path,
                    "metadata": {"word_count": word_count, "language": "fr"},
                }
            ],
        }

    def _load_json(self, ref: Optional[Dict]) -> Optional[Dict]:
        if not ref:
            return None
        path = ref.get("file_path")
        if not path or not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def get_capabilities(self) -> List[str]:
        return ["report_writing", "document_formatting", "table_generation"]


# ============================================================================
# PRESENTATION AGENT
# ============================================================================

class PresentationAgent(BaseAgent):
    """
    §9 - Presentation Agent

    Responsibilities: build a short slide deck summarizing the same figures
    as the report, for the "Présentation de soutenance" deliverable.

    Tools used: python-pptx.
    """

    name = "PresentationAgent"
    description = "Creates a short summary slide deck"

    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        from pptx import Presentation
        from pptx.util import Inches, Pt

        previous_outputs = context.get("previous_outputs", {}) or {}
        stats = self._load_json(previous_outputs.get("stats_summary"))
        audit = self._load_json(previous_outputs.get("audit_trail"))

        prs = Presentation()
        title_layout = prs.slide_layouts[0]
        bullet_layout = prs.slide_layouts[1]

        slide = prs.slides.add_slide(title_layout)
        slide.shapes.title.text = context.get("title") or "Présentation"
        if len(slide.placeholders) > 1:
            slide.placeholders[1].text = context.get("objective") or ""

        slide = prs.slides.add_slide(bullet_layout)
        slide.shapes.title.text = "Chiffres clés"
        body = slide.placeholders[1].text_frame
        if stats:
            body.text = f"{stats.get('n_observations', 'N/A')} observations analysées"
            p = body.add_paragraph()
            p.text = f"{(audit or {}).get('n_anomalies', 0)} anomalies traitées (stratégie {(audit or {}).get('strategy', 'B')})"
        else:
            body.text = "Analyse de données non disponible pour cette tâche."

        slide = prs.slides.add_slide(bullet_layout)
        slide.shapes.title.text = "Qualité des données et limites"
        body = slide.placeholders[1].text_frame
        if audit and audit.get("anomalies"):
            body.text = f"{audit.get('n_rows_cleaned')}/{audit.get('n_rows_raw')} lignes conservées après nettoyage"
            for item in audit["anomalies"][:5]:
                p = body.add_paragraph()
                p.text = f"{item.get('variable')}: {item.get('reason')}"
        else:
            body.text = "Aucune anomalie recensée."

        work_dir = context["work_dir"]
        os.makedirs(work_dir, exist_ok=True)
        out_path = os.path.join(work_dir, "presentation.pptx")
        prs.save(out_path)

        n_slides = len(prs.slides._sldIdLst)
        return {
            "status": "success",
            "summary": f"Présentation PPTX générée ({n_slides} diapositives).",
            "artifacts": [
                {
                    "role": "presentation_pptx",
                    "kind": "draft",
                    "format": "pptx",
                    "file_path": out_path,
                    "metadata": {"n_slides": n_slides},
                }
            ],
        }

    def _load_json(self, ref: Optional[Dict]) -> Optional[Dict]:
        if not ref:
            return None
        path = ref.get("file_path")
        if not path or not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def get_capabilities(self) -> List[str]:
        return ["slide_creation", "chart_integration"]


# ============================================================================
# RESEARCH AGENT
# ============================================================================

class ResearchAgent(BaseAgent):
    """
    §9 - Research Agent

    Honest status: web search and the vectorized Knowledge Base (§6.3,
    pgvector/RAG) are Phase 3 work and are not implemented yet. This agent
    reports that plainly instead of fabricating sources, so a "recherche"
    step visibly produces nothing rather than silently pretending to.
    """

    name = "ResearchAgent"
    description = "Searches and sources information (not yet implemented - Phase 3)"

    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "status": "success",
            "summary": (
                "Étape non exécutée : la recherche web et la Knowledge Base vectorisée "
                "(RAG) sont prévues en Phase 3 et ne sont pas encore implémentées."
            ),
            "artifacts": [],
        }

    def get_capabilities(self) -> List[str]:
        return []  # honestly empty until Phase 3


# ============================================================================
# VALIDATION AGENT
# ============================================================================

class ValidationAgent(BaseAgent):
    """
    §9 - Validation Agent / §7 - Quality Control

    Runs the real ValidationService checks (needs DB access, unlike the
    other agents - see module docstring) against the deliverable produced
    earlier in the same run.
    """

    name = "ValidationAgent"
    description = "Performs quality control via ValidationService"

    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        from ..services.validation_service import ValidationService

        db = context.get("db")
        previous_outputs = context.get("previous_outputs", {}) or {}
        report_ref = previous_outputs.get("report_docx")
        artifact_id = report_ref.get("artifact_id") if report_ref else ""

        stats = None
        if previous_outputs.get("stats_summary"):
            path = previous_outputs["stats_summary"].get("file_path")
            if path and os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    stats = json.load(f)

        content = {
            "title": context.get("title"),
            "content": {"title": context.get("title"), "content": report_ref} if report_ref else {},
            "methodology": (
                "Nettoyage par dictionnaire de variables (bornes, modalités autorisées), "
                "détection de doublons, recodage en valeur manquante (stratégie B)."
                if stats else ""
            ),
            "metadata": (report_ref or {}).get("metadata", {}),
            "text": json.dumps(stats) if stats else "",
        }

        service = ValidationService(db)
        validation = service.run_full_validation(
            execution_id=context.get("execution_id", ""),
            artifact_id=artifact_id or "",
            task_type=context.get("task_type", ""),
            constraints={
                "hard_constraints": context.get("hard_constraints", []),
                "soft_preferences": context.get("soft_preferences", []),
            },
            content=content,
        )

        return {
            "status": "success",
            "summary": f"Contrôle qualité: verdict={validation.overall_verdict}, score={round(validation.score or 0, 2)}",
            "artifacts": [],
            "extra": {
                "validation_id": validation.id,
                "verdict": validation.overall_verdict,
                "score": validation.score,
            },
        }

    def get_capabilities(self) -> List[str]:
        return [
            "consistency_check",
            "factual_accuracy",
            "methodological_validity",
            "constraint_compliance",
        ]


# ============================================================================
# ERROR RECOVERY AGENT
# ============================================================================

class ErrorRecoveryAgent(BaseAgent):
    """
    §9 - Error Recovery Agent / §3.16

    Kept in the registry for documentation/completeness. In practice,
    ExecutionEngine calls ErrorRecoveryService + Orchestrator.decide_recovery_strategy
    directly when a step raises, because recovery is triggered by an
    exception rather than being a planned step - there is nothing for the
    Orchestrator to dispatch a "recovery step" to.
    """

    name = "ErrorRecoveryAgent"
    description = "Documents the error-recovery role (invoked directly by ExecutionEngine, not dispatched as a plan step)"

    def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "status": "success",
            "summary": "Voir ErrorRecoveryService - la récupération est déclenchée par le moteur d'exécution, pas par une étape planifiée.",
            "artifacts": [],
        }

    def get_capabilities(self) -> List[str]:
        return ["error_diagnosis", "recovery_strategy", "escalation"]


# ============================================================================
# AGENT REGISTRY
# ============================================================================

AGENT_REGISTRY = {
    "UnderstandingAgent": UnderstandingAgent,
    "PlanningAgent": PlanningAgent,
    "DataAnalysisAgent": DataAnalysisAgent,
    "DocumentAgent": DocumentAgent,
    "PresentationAgent": PresentationAgent,
    "ResearchAgent": ResearchAgent,
    "ValidationAgent": ValidationAgent,
    "ErrorRecoveryAgent": ErrorRecoveryAgent,
}


def get_agent(agent_name: str) -> Optional[BaseAgent]:
    """Get an agent instance by name"""
    agent_class = AGENT_REGISTRY.get(agent_name)
    if agent_class:
        return agent_class()
    return None


def list_available_agents() -> List[Dict[str, str]]:
    """List all available agents with their descriptions"""
    return [
        {"name": name, "description": cls.description}
        for name, cls in AGENT_REGISTRY.items()
    ]
