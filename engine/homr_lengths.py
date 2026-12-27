# SPDX-License-Identifier: AGPL-3.0-only
from collections import Counter, defaultdict, namedtuple
from copy import copy
from fractions import Fraction
from math import lcm, log

import numpy as np
from homr.music_xml.tokens import time_signature_of
from homr.transformer.configs import default_config
from homr.transformer.vocabulary import EncodedSymbol, empty, kern_to_symbol_duration

TOKENS = {token: index for token, index in default_config.rhythm_vocab.items()
          if token.startswith(("note_", "rest_")) and not token.endswith("m")}
PARTS_OF_A_WHOLE = {token: kern_to_symbol_duration(token.split("_")[1]).fraction for token in TOKENS}
WHOLE = lcm(*(part.denominator for part in PARTS_OF_A_WHOLE.values()))
LENGTHS = {token: int(part * WHOLE) for token, part in PARTS_OF_A_WHOLE.items()}
SIGN = "timeSignature"
WHOLE_BAR_RESTS = ("rest_0", "rest_1")
SECTION_ENDS = ("doublebarline", "bolddoublebarline", "repeatStart", "repeatEnd", "repeatEndStart")
Carried = namedtuple("Carried", "sign after_a_section_end")
RESTS = ("rest_2", "rest_4", "rest_4.", "rest_8", "rest_8.", "rest_16")
SIMPLEST_LAST = sorted((token for token in TOKENS if LENGTHS[token]), key=lambda token: (-token.count("."), -len(token), token))
WRITTEN = {(token[:4], LENGTHS[token]): token for token in SIMPLEST_LAST}
QUARTER, THREE_EIGHTHS = WHOLE // 4, 3 * WHOLE // 8

TUPLETS = {3: 2, 2: 3, 4: 3, 5: 4, 7: 4, 9: 8, 11: 8, 13: 8}
IN_COMPOUND_METRE_ONLY = (2, 4)
COST_OF_A_TUPLET = defaultdict(lambda: 4.5, {1: 2.5, 2: 2.5, 3: 2.5})
COST_OF_A_VOICE_BREAKING_OFF = 3
COST_OF_A_MISSED_REST = 0.7
COST_OF_A_WRONG_LENGTH = 9
COST_OF_NO_WAY = 99
LEAST_CHANCE, LEAST_CHANCE_OF_A_REST = 0.0015, 0.004
SURE_OF_A_LENGTH, FEWEST_SURE_BARS, MOST_ALIKE = 0.65, 4, 0.25
MOST_FOR_A_NOTE, MOST_FOR_A_CHORD, MOST_FOR_A_BAR = 5, 10, 20


def is_timed(symbol):
    return symbol.rhythm in TOKENS


def costs_of_tokens(symbols, kind, least_chance):
    weights = np.array([symbol.chances[0] for symbol in symbols], float)
    chances = (weights - np.logaddexp.reduce(weights, axis=1, keepdims=True)).mean(axis=0)
    as_read = chances[TOKENS[symbols[0].rhythm]]
    return {token: max(0, as_read - chances[index]) for token, index in TOKENS.items()
            if token.startswith(kind) and chances[index] > log(least_chance)}


def without_tuplet(token):
    kind, value = token.split("_")
    number = value.rstrip(".")
    if number.isdigit() and number != "0":
        for printed, played in TUPLETS.items():
            plain, rest = divmod(int(number) * played, printed)
            if not rest and plain & (plain - 1) == 0:
                return f"{kind}_{plain}{value[len(number):]}"
    return token


def tuplets_of(beam, compound=True):
    return [(printed, played) for printed, played in TUPLETS.items()
            if (compound or printed not in IN_COMPOUND_METRE_ONLY) and sum(beam) % (printed * min(beam)) == 0 and all(("note", length * played // printed) in WRITTEN for length in beam)]


def beams_of(bar, lengths=lambda token: LENGTHS[without_tuplet(token)]):
    beams, unfinished = {}, {}
    for place, chord in enumerate(bar):
        by_voice = defaultdict(list)
        for symbol in chord:
            if is_timed(symbol) and LENGTHS[symbol.rhythm]:
                by_voice[symbol.position].append(symbol)
        for voice, symbols in by_voice.items():
            signs = " ".join(symbol.slur for symbol in symbols)
            if "beamStart" in signs or ("beam" in signs and voice not in unfinished):
                unfinished[voice] = []
            if voice in unfinished:
                unfinished[voice].append(min(lengths(symbol.rhythm) for symbol in symbols))
                beams[place, voice] = unfinished[voice]
                if "beamStop" in signs:
                    del unfinished[voice]
    return beams


def lengths_for(token, symbols, beam, compound=True):
    costs = costs_of_tokens(symbols, token[:5], LEAST_CHANCE) | {token: 0}
    found = [(cost, other, None) for other, cost in sorted(costs.items(), key=lambda item: item[1])[:MOST_FOR_A_NOTE]]
    if beam:
        plain = without_tuplet(token)
        for printed, played in [(1, 1), *tuplets_of(beam, compound)]:
            in_the_tuplet = WRITTEN.get((token[:4], LENGTHS[plain] * played // printed))
            if in_the_tuplet:
                found.append((0, in_the_tuplet, printed))
    return found


def missed_rests(chord):
    first = next(symbol for symbol in chord if is_timed(symbol))
    costs = costs_of_tokens([first], "rest_", LEAST_CHANCE_OF_A_REST)
    return [(COST_OF_A_MISSED_REST + costs[rest], first.position, rest) for rest in RESTS if rest in costs]


def ways_to_read(bar, metre=None, compound=True, as_printed=False):
    beams = beams_of(bar)
    ways = {(0, (), (), ()): (0, None)}
    for place, chord in enumerate(bar):
        alike = defaultdict(list)
        for symbol in chord:
            if is_timed(symbol):
                alike[symbol.position, symbol.rhythm].append(symbol)
        if not alike:
            continue
        together = [(0, [])]
        for (voice, token), symbols in alike.items():
            beam = beams.get((place, voice))
            together = [(cost + more, [*notes, (voice, length, tuplet, beam)]) for cost, notes in together
                        for more, length, tuplet in ([(0, token, None)] if as_printed else lengths_for(token, symbols, beam, compound))]
            together = sorted(together, key=lambda way: way[0])[:MOST_FOR_A_CHORD]
        rests = [] if as_printed else missed_rests(chord)
        longer = {}
        for moment, (cost, before) in ways.items():
            starts = [(cost, moment, None)]
            for rest_cost, voice, rest in rests:
                more, later = after(moment, [(voice, rest, None, None)], metre)
                starts.append((cost + rest_cost + more, later, (voice, rest)))
            for cost, start, rest in starts:
                for chord_cost, notes in together:
                    more, later = after(start, notes, metre)
                    total = cost + chord_cost + more
                    if later and (later not in longer or longer[later][0] > total):
                        longer[later] = total, (before, place, rest, {key: length for key, (_, length, *_) in zip(alike, notes)})
        ways = dict(sorted(longer.items(), key=lambda way: way[1][0])[:MOST_FOR_A_BAR])
    read = {}
    for (clock, sounding, ends, _), (cost, chosen) in ways.items():
        length = max([clock, *sounding, *(end for _, end in ends)])
        cost += COST_OF_A_VOICE_BREAKING_OFF * sum(end < length for _, end in ends)
        if length not in read or read[length][0] > cost:
            read[length] = cost, chosen
    return read


def after(moment, notes, metre):
    clock, sounding, ends, tuplets = moment
    ends, tuplets, cost, lengths = dict(ends), dict(tuplets), 0, defaultdict(list)
    for voice, token, tuplet, beam in notes:
        length = metre if metre and token in WHOLE_BAR_RESTS else LENGTHS[token]
        if not length:
            continue
        lengths[voice].append(length)
        if beam:
            begun, tuplet_before = tuplets.get(voice, (None, None))
            if begun != id(beam):
                cost += COST_OF_A_TUPLET[tuplet] if tuplet else 0
            elif tuplet != tuplet_before:
                return 0, None
            tuplets[voice] = id(beam), tuplet
    if lengths:
        start = max([clock, *(ends.get(voice, 0) for voice in lengths)])
        cost += COST_OF_A_VOICE_BREAKING_OFF * sum(not ends.get(voice, 0) == clock == start for voice in lengths)
        ends |= {voice: start + min(of_voice) for voice, of_voice in lengths.items()}
        clock, *sounding = sorted({end for end in sounding if end > start}
                                  | {start + length for of_voice in lengths.values() for length in of_voice})
    return cost, (clock, tuple(sounding), tuple(sorted(ends.items())), tuple(sorted(tuplets.items())))


def written_out(bar, chosen, cost):
    rests, lengths = {}, {}
    while chosen:
        chosen, place, rests[place], lengths[place] = chosen
    written = []
    for place, chord in enumerate(bar):
        if rests.get(place):
            voice, rest = rests[place]
            written.append([EncodedSymbol(rest, empty, empty, empty, empty, voice)])
        written.append([with_length(symbol, lengths.get(place, {}).get((symbol.position, symbol.rhythm), symbol.rhythm), cost)
                        if is_timed(symbol) else symbol for symbol in chord])
    return written


def with_length(symbol, token, cost):
    changed = copy(symbol)
    changed.rhythm, changed._duration, changed.cost_of_the_bar = token, None, cost
    return changed


def in_bars(chords):
    bars = [[]]
    for chord in chords:
        bars[-1].append(chord)
        if any("barline" in symbol.rhythm or "repeat" in symbol.rhythm for symbol in chord):
            bars.append([])
    return [bar for bar in bars if bar]


def has(bar, *beginnings):
    return any(symbol.rhythm.startswith(beginnings) for chord in bar for symbol in chord)


def is_solvable(bar):
    return has(bar, *TOKENS) and not any(symbol.rhythm.endswith("m") for chord in bar for symbol in chord)


def printed_metre(sign):
    beats, beat_type = sign.rhythm.removeprefix(SIGN).split("/")
    return int(beats) * WHOLE // int(beat_type) if beats else None


def is_compound(sign, bars):
    beats, beat_type = sign.rhythm.removeprefix(SIGN).split("/")
    if not beats.isdigit() or int(beats) % 3:
        return False
    if int(beats) > 3:
        return True
    unit = WHOLE // int(beat_type)
    return any(beam == [unit] * 3 for bar in bars for beam in beams_of(bar, LENGTHS.get).values())


def holds_together_short(bar, metre, compound):
    return any(length < metre and cost == 0 for length, (cost, _) in ways_to_read(bar, metre, compound, as_printed=True).items())


def estimated_metre(bars, fewest):
    ways = [ways_to_read(bar) for bar in bars if is_solvable(bar) and not has(bar, *WHOLE_BAR_RESTS)]
    if len(ways) < fewest:
        return None
    likely = {length for of_bar in ways for length in sorted(of_bar, key=lambda length: of_bar[length][0])[:3]}

    def cost(metre):
        return sum(min(COST_OF_A_WRONG_LENGTH, of_bar[metre][0]) if metre in of_bar else COST_OF_A_WRONG_LENGTH for of_bar in ways)

    return min(sorted(likely), key=cost, default=None)


def chance_as_read(symbol):
    weights = symbol.chances[0]
    return 1 / np.exp(weights - weights.max()).sum()


def length_as_surely_read(bar):
    moment, cost = (0, (), (), ()), 0
    for chord in bar:
        timed = [symbol for symbol in chord if is_timed(symbol)]
        if any(chance_as_read(symbol) < SURE_OF_A_LENGTH for symbol in timed):
            return None
        if timed:
            more, moment = after(moment, [(symbol.position, symbol.rhythm, None, None) for symbol in timed], None)
            cost += more
    clock, sounding, ends, _ = moment
    length = max([clock, *sounding, *(end for _, end in ends)])
    return length if not cost and all(end == length for _, end in ends) else None


def have_no_common_length(bars):
    bars = [bar for bar in bars if is_solvable(bar) and not has(bar, *WHOLE_BAR_RESTS)]
    lengths = Counter(filter(None, map(length_as_surely_read, bars)))
    surely_read = lengths.total()
    return (surely_read >= FEWEST_SURE_BARS and 2 * surely_read >= len(bars)
            and max(lengths.values()) <= MOST_ALIKE * surely_read)


def is_unmeasured(parts):
    return all(not any(has(bar, SIGN) for bar in bars) and have_no_common_length(bars) for bars in map(in_bars, parts))


def with_tuplets_doubted(chords):
    return [[with_length(symbol, symbol.rhythm, COST_OF_A_WRONG_LENGTH) if holds_a_tuplet and is_timed(symbol) else symbol for symbol in chord]
            for bar in in_bars(chords) for holds_a_tuplet in [has_a_tuplet(bar)] for chord in bar]


def has_a_tuplet(bar):
    return any(is_timed(symbol) and without_tuplet(symbol.rhythm) != symbol.rhythm for chord in bar for symbol in chord)


def filled(bar, metre, compound=True):
    ways = {length: (cost + COST_OF_A_WRONG_LENGTH * (length != metre), chosen)
            for length, (cost, chosen) in ways_to_read(bar, metre, compound).items()}
    cost, chosen = min(ways.values(), key=lambda way: way[0], default=(COST_OF_NO_WAY, None))
    return written_out(bar, chosen, cost)


def beats_are_three_eighths(bars, metre):
    solved = [filled(bar, metre) for bar in bars if is_solvable(bar)]
    beams = [sum(beam) for bar in solved for beam in {id(beam): beam for beam in beams_of(bar, LENGTHS.get).values()}.values()]
    not_of_three = [beam for beam in beams if beam == QUARTER or beam > THREE_EIGHTHS]
    return metre % THREE_EIGHTHS == 0 and beams.count(THREE_EIGHTHS) > len(not_of_three)


def in_the_metre(chords, carried=None):
    carried, at_an_edge = carried or (None, True)
    stretches = [[]]
    for bar in in_bars(chords):
        if has(bar, SIGN):
            stretches.append([])
        stretches[-1].append(bar)
    written = []
    for bars in filter(None, stretches):
        signs = [symbol for chord in bars[0] for symbol in chord if symbol.rhythm.startswith(SIGN)]
        metre = printed_metre(signs[-1]) if signs else carried and printed_metre(carried)
        if metre is None:
            if metre := estimated_metre(bars, 1 if signs else FEWEST_SURE_BARS):
                if not signs:
                    signs = [EncodedSymbol(f"{SIGN}/{8 if beats_are_three_eighths(bars, metre) else 4}")]
                    written.append(signs)
                signs[-1].rhythm = "{}{}/{}".format(SIGN, *time_signature_of(signs[-1].rhythm, Fraction(metre, WHOLE)))
                metre = printed_metre(signs[-1])
            if signs and any(has(bar, "note_") for bar in bars):
                signs[-1].guessed = True
        carried = signs[-1] if signs else carried
        compound = bool(carried) and is_compound(carried, bars)
        for bar in bars:
            written += in_the_bar(bar, metre, compound, at_an_edge or has(bar, *SECTION_ENDS)) if metre and is_solvable(bar) else bar
            if has(bar, *TOKENS):
                at_an_edge = has(bar, *SECTION_ENDS)
    return written, Carried(carried, at_an_edge)


def in_the_bar(bar, metre, compound, at_an_edge):
    solved = filled(bar, metre, compound)
    if not holds_together_short(bar, metre, compound):
        return solved
    if [symbol.rhythm for chord in solved for symbol in chord] != [symbol.rhythm for chord in bar for symbol in chord]:
        return written_out(bar, None, COST_OF_NO_WAY)
    for symbol in timed_in(solved):
        symbol.may_be_an_upbeat = at_an_edge
    return solved


def timed_in(bar):
    return [symbol for chord in bar for symbol in chord if is_timed(symbol)]


def length_as_written(bar):
    ways = ways_to_read(bar, as_printed=True)
    return min(ways, key=lambda length: ways[length][0], default=None)


def trust_the_upbeats_all_parts_share(parts):
    in_parts = [in_bars(chords) for chords in parts]
    if len({len(bars) for bars in in_parts}) > 1:
        return
    for bars in zip(*in_parts):
        read = [(bar, length_as_written(bar)) for bar in bars if timed_in(bar)]
        shared = {length for bar, length in read if has(bar, "note_")} or {length for _, length in read}
        if len(shared) == 1:
            for symbol in (symbol for bar, length in read if length in shared for symbol in timed_in(bar)):
                if getattr(symbol, "may_be_an_upbeat", False):
                    symbol.cost_of_the_bar = 0
