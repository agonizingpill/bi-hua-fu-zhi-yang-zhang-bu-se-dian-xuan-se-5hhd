from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, FiniteFloat, StringConstraints

Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class ChipReading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chip: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    old_l: FiniteFloat
    old_a: FiniteFloat
    old_b: FiniteFloat
    new_l: FiniteFloat
    new_a: FiniteFloat
    new_b: FiniteFloat


class SubmitCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    chips: list[ChipReading]


class ActivateCalibration(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    token: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class AcceptTrial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: Code
    instrument: Literal['旧仪', '新仪']
    read_l: FiniteFloat
    read_a: FiniteFloat
    read_b: FiniteFloat
    target_l: FiniteFloat
    target_a: FiniteFloat
    target_b: FiniteFloat


class ResampleTrial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: Code
    read_l: FiniteFloat
    read_a: FiniteFloat
    read_b: FiniteFloat
