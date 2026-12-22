# SPDX-License-Identifier: AGPL-3.0-only
"""Reads the picture of one staff with homr's own decoder and with the rewritten one (homr_decoder_in_place.py): python check_homr_decoder.py STAFF.png"""
import sys
from pathlib import Path

import cv2
import numpy as np
import onnxruntime
from homr.transformer.configs import default_config
from homr.transformer.staff2score import Staff2Score

sys.path.append(str(Path(__file__).parents[1] / "engine"))
from homr_staffs import BRANCHES, StaffReader

SAME_PLACE = 0.01

default_config.use_gpu_inference = False
staff = cv2.imread(sys.argv[1], cv2.IMREAD_GRAYSCALE)
original, rewritten = Staff2Score(default_config).predict(staff), StaffReader(onnxruntime.InferenceSession).predict(staff)
signs, signs_rewritten = ([[getattr(symbol, branch.removesuffix("s")) for branch in BRANCHES] for symbol in symbols] for symbols in (original, rewritten))
if not signs or signs != signs_rewritten or not all(np.allclose(symbol.coordinates, other.coordinates, atol=SAME_PLACE)
                                                    for symbol, other in zip(original, rewritten)):
    sys.exit("BUILD STOPPED: homr's rewritten decoder does not read a staff as the original does")
print(f"homr's rewritten decoder reads the {len(signs)} symbols of a staff as the original does")
