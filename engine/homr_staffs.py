# SPDX-License-Identifier: AGPL-3.0-only
from pathlib import Path

import numpy as np
import onnxruntime
from homr.transformer.configs import default_config
from homr.transformer.staff2score import _transform
from homr.transformer.vocabulary import EncodedSymbol

IN_PLACE = "decoder_in_place.onnx"
BRANCHES = ("rhythms", "pitchs", "lifts", "positions", "articulations", "slurs")
FED_BACK = ("rhythms", "pitchs", "lifts", "articulations", "slurs")
WITH_CHANCES = 3
NOT_WORDS = ("[BOS]", "[EOS]", "[PAD]")
VOCABULARY = [{number: word for word, number in words.items() if word not in NOT_WORDS} for words in (
    default_config.rhythm_vocab, default_config.pitch_vocab, default_config.lift_vocab,
    default_config.position_vocab, default_config.articulation_vocab, default_config.slur_vocab)]
START = {"rhythms": 1, "pitchs": 0, "lifts": 0, "articulations": 0, "slurs": 0}
MEMORIES = default_config.decoder_depth * 4
HEADS = default_config.decoder_heads
NOTHING_YET = np.zeros((1, HEADS, 0, default_config.decoder_dim // HEADS), np.float32)


class StaffReader:
    def __init__(self, open_model):
        paths = default_config.filepaths
        self.encoder = open_model(paths.encoder_path)
        self.first_step = open_model(paths.decoder_path)
        self.next_steps = open_model(str(Path(paths.decoder_path).with_name(IN_PLACE)))

    def predict(self, image):
        picture = self.encoder.run(None, {"input": _transform(image=image)})[0]
        *scores, place, memories = self._first(picture)
        binding = self._bound_to(memories, picture)
        symbols = []
        for step in range(1, default_config.max_seq_len + 1):
            chosen = [int(score[0, -1].argmax()) for score in scores]
            if chosen[0] == default_config.eos_token:
                break
            symbols.append(_symbol(chosen, scores, place))
            if step == default_config.max_seq_len:
                break
            for branch, token in zip(BRANCHES, chosen):
                if branch in FED_BACK:
                    binding.bind_cpu_input(branch, np.array([[token]]))
            binding.bind_cpu_input("cache_len", np.array([step]))
            binding.bind_cpu_input("past_length_cross", np.array([picture.shape[1] + step - 1], np.int32))
            self.next_steps.run_with_iobinding(binding)
            *scores, place = [output.numpy().copy() for output in binding.get_outputs()[:len(BRANCHES) + 1]]
        return symbols

    def _first(self, picture):
        inputs = {branch: np.array([[token]]) for branch, token in START.items()}
        inputs |= {"context": picture, "cache_len": np.array([0])} | {f"cache_in{number}": NOTHING_YET for number in range(MEMORIES)}
        outputs = self.first_step.run(None, inputs)
        return *outputs[:len(BRANCHES) + 1], outputs[len(BRANCHES) + 1:]

    def _bound_to(self, memories, picture):
        binding = self.next_steps.io_binding()
        binding.bind_cpu_input("context", picture[:, :1].copy())
        for name in [*(f"out_{branch}" for branch in BRANCHES), "attention"]:
            binding.bind_output(name)
        for number, first in enumerate(memories):
            batch, heads, length, size = first.shape
            room = np.zeros((batch, heads, length + default_config.max_seq_len - 1, size), np.float32)
            room[:, :, :length] = first
            memory = onnxruntime.OrtValue.ortvalue_from_numpy(room)
            binding.bind_ortvalue_input(f"cache_in{number}", memory)
            binding.bind_ortvalue_output(f"cache_out{number}", memory)
        return binding


def _symbol(chosen, scores, place):
    rhythm, pitch, lift, position, articulation, slur = (words[token] for words, token in zip(VOCABULARY, chosen))
    symbol = EncodedSymbol(rhythm=rhythm, pitch=pitch, lift=lift, articulation=articulation, slur=slur, position=position, coordinates=place)
    symbol.chances = [score[0, -1] for score in scores[:WITH_CHANCES]]
    return symbol
