from pydantic import BaseModel, Field, ConfigDict

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')

class AnalysisRow(Strict):
    cells:list[str]
    evidence_ids:list[str]=Field(min_length=1)

class ReviewRow(Strict):
    cells:list[str]
    tender_evidence_ids:list[str]=Field(min_length=1)
    bid_evidence_ids:list[str]

class AnalysisTable(Strict):
    heading:str
    columns:list[str]=Field(min_length=1)
    rows:list[AnalysisRow]

class ReviewTable(Strict):
    heading:str
    columns:list[str]=Field(min_length=1)
    rows:list[ReviewRow]

class AnalysisReport(Strict):
    title:str=Field(min_length=1)
    tables:list[AnalysisTable]=Field(min_length=1)
    notes:str

class ReviewReport(Strict):
    title:str=Field(min_length=1)
    tables:list[ReviewTable]=Field(min_length=1)
    notes:str
