# SPDX-License-Identifier: Apache-2.0
"""Experimental file client for the signed INT8 cold K-pair model."""

from hashlib import sha256


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)
