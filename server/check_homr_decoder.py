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
from homr_staffs import BRANCHES, WITH_CHANCES, StaffReader

SAME_PLACE, SAME_CHANCE = 0.01, 0.001


class KeptOutputs(onnxruntime.IOBinding):
    chances = []

    def get_outputs(self):
        outputs = super().get_outputs()
        self.chances.append([output.numpy()[0, -1] for output in outputs[:WITH_CHANCES]])
        return outputs


def chances_in(scores):
    return [np.exp(score - score.max()) / np.exp(score - score.max()).sum() for score in scores]


def same(symbol, other, scores):
    return (all(getattr(symbol, branch.removesuffix("s")) == getattr(other, branch.removesuffix("s")) for branch in BRANCHES)
            and np.allclose(symbol.coordinates, other.coordinates, atol=SAME_PLACE)
            and all(np.allclose(chance, chance_rewritten, atol=SAME_CHANCE)
                    for chance, chance_rewritten in zip(chances_in(scores), chances_in(other.chances))))


default_config.use_gpu_inference = False
staff = cv2.imread(sys.argv[1], cv2.IMREAD_GRAYSCALE)
homr_itself = Staff2Score(default_config)
homr_itself.decoder.io_binding = KeptOutputs(homr_itself.decoder.net)
original, rewritten = homr_itself.predict(staff), StaffReader(onnxruntime.InferenceSession).predict(staff)
if not original or len(original) != len(rewritten) or not all(map(same, original, rewritten, KeptOutputs.chances)):
    sys.exit("BUILD STOPPED: homr's rewritten decoder does not read a staff as the original does")
print(f"homr's rewritten decoder reads the {len(original)} symbols of a staff as the original does")
