# SPDX-License-Identifier: Apache-2.0
"""Spatial training operators bound to an explicit B2 session."""

from .codec import PatchCodec, PatchCodes, taper
from .convolution import Convolution
from .coordinates import Coordinates, affine_2d, compose, identity
from .deform import DeformConv, DeformFields
from .deform_layer import DeformConvNd, DeformPredictor, Prediction
from .flow import Flow
from .grid import AffineGrid, GridSample
from .layer import ConvNd, FrozenConv, fold_batch_norm
from .patches import Patches
from .pool_layer import PoolNd
from .pooling import Extrema, Pooling
from .pyramid import Bands, FeaturePyramid, Pyramid
from .region_pyramid import PyramidROI, RegionAssignment
from .resize import Resize, ResizeNd, Scale
from .roi import ROI, RegionPool, pack_boxes
from .tiles import TileCost, TilePlan, Tiles
from .unpool import MaxUnpoolNd, Unpool
from .warp import Jitter, Warp
from .window import Window

__all__ = [
    "AffineGrid", "Bands", "ConvNd", "Convolution", "Coordinates", "Extrema", "FeaturePyramid",
    "DeformConv", "DeformConvNd", "DeformFields", "DeformPredictor", "Flow", "FrozenConv",
    "GridSample", "Jitter", "MaxUnpoolNd", "Prediction",
    "PatchCodec", "PatchCodes", "Patches", "PoolNd", "Pooling", "Pyramid", "Resize", "ResizeNd",
    "PyramidROI", "ROI", "RegionAssignment", "RegionPool", "Scale", "TileCost", "TilePlan",
    "Tiles", "Unpool", "Warp", "Window", "affine_2d", "compose", "fold_batch_norm", "identity",
    "pack_boxes", "taper",
]
