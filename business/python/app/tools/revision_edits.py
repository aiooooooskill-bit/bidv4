"""DOCX修订的唯一参数契约；原生工具和业务执行共用Pydantic约束。"""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

Index = Annotated[int, Field(gt=0, strict=True)]
Nonempty = Annotated[str, Field(min_length=1)]

class Edit(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    # The structured tool protocol may explicitly send null for fields that do
    # not apply to a variant. Non-null values remain forbidden for that variant.
    para: None = None
    table: None = None
    row: None = None
    col: None = None
    find: None = None
    text: None = None
    style: None = None

class ParagraphReplace(Edit):
    para: Index
    action: Literal['replace']
    find: Nonempty
    text: str

class ParagraphInsert(Edit):
    para: Index
    action: Literal['insert_after']
    text: str
    style: str | None = None

class ParagraphDelete(Edit):
    para: Index
    action: Literal['delete']
    find: Nonempty | None = None
    text: Literal[''] | None = None

class CellReplace(Edit):
    table: Index
    row: Index
    col: Index
    action: Literal['replace']
    find: Nonempty
    text: str

class CellFill(Edit):
    table: Index
    row: Index
    col: Index
    action: Literal['fill']
    text: Nonempty

ParagraphEdit = Annotated[ParagraphReplace | ParagraphInsert | ParagraphDelete, Field(discriminator='action')]
CellEdit = Annotated[CellReplace | CellFill, Field(discriminator='action')]
RevisionEdit = ParagraphEdit | CellEdit
RevisionEdits = Annotated[list[RevisionEdit], Field(min_length=1)]
EDITS = TypeAdapter(RevisionEdits)
