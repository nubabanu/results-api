# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Zuhal Karadavut

"""Settings read once from RESULTS_API_* environment variables. None of them is a secret."""

import os
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

PREFIX = "RESULTS_API_"
MAX_PROXY_HOPS = 5  # more proxies than this in front of one app means a misconfiguration


class Tracing(StrEnum):
    OFF = "off"
    CONSOLE = "console"


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cors_allow_localhost: bool = Field(
        False, description="Also allow http://localhost origins, for development."
    )
    trusted_proxy_hops: int = Field(
        0, ge=0, le=MAX_PROXY_HOPS, description="Proxies in front of the app that append to X-Forwarded-For."
    )
    tracing: Tracing = Tracing.OFF

    @classmethod
    def from_env(cls) -> Self:
        names = {f"{PREFIX}{field.upper()}": field for field in cls.model_fields}
        return cls.model_validate(
            {field: os.environ[name] for name, field in names.items() if name in os.environ}
        )
