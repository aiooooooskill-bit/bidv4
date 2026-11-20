"""Agent 工具包。"""
from .company_asset import read_company_asset
from .assemble_tender import assemble_tender
from .build_preparation import build_preparation
from .check_pipeline import check_pipeline_state
from .check_residue import check_name_residue
from .docx_ops import docx_assemble_volume, docx_comment_add, docx_diagram_insert, docx_html_figure, docx_image_insert, docx_material_inject, docx_section_create, docx_section_read, edit_docx, docx_source_inject, docx_source_replace
from .publish import publish_artifact
from .read import read_artifact
from .search_knowledge import search_company_assets, search_references
from .task_progress import update_task_progress
from .templates import list_templates
from .validate_analysis import validate_analysis
from .validate_body import validate_body
from .web_fetch import fetch_url
from .outline import check_outline, compose_outline, write_source_deliverables
from .guide import guide_candidates, plan_guide, return_guide_material
from .body_repartition import docx_section_repartition
from .document_format import docx_format_rule
from .lot_candidates import identify_lots
from .lot_analysis import lot_analysis_context, write_lot_analysis, write_analysis
from .lot_inputs import lot_input_context, plan_lot_inputs
TOOLS_OUTLINE = [write_source_deliverables, check_outline, compose_outline]
TOOLS = [read_company_asset, build_preparation, assemble_tender,  publish_artifact, read_artifact, search_company_assets, search_references, check_name_residue, check_pipeline_state, validate_analysis, validate_body, update_task_progress, fetch_url, list_templates, docx_section_create, docx_section_read, docx_material_inject, docx_source_inject, docx_source_replace, docx_image_insert, docx_comment_add, docx_diagram_insert, docx_html_figure, edit_docx, docx_assemble_volume]
TOOLS += TOOLS_OUTLINE
TOOLS += [guide_candidates, plan_guide, return_guide_material]
TOOLS += [docx_section_repartition]
TOOLS += [docx_format_rule]
TOOLS += [identify_lots]
TOOLS += [write_analysis, lot_analysis_context, write_lot_analysis, lot_input_context, plan_lot_inputs]
