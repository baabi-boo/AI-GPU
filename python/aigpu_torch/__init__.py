# SPDX-License-Identifier: Apache-2.0
"""Explicit PyTorch registration for B2 development.

Importing this package does not initialize a device, compile a library or
claim PyTorch's global private dispatch slot. See `aigpu_torch.register`.
"""

from .registration import Configuration, configuration, is_registered, register

__all__ = ["Configuration", "configuration", "is_registered", "register"]
