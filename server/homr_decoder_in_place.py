# SPDX-License-Identifier: AGPL-3.0-only
"""Writes homr's decoder once more, as engine/homr_staffs.py uses it from the second symbol of a staff on: python homr_decoder_in_place.py DECODER.onnx OUT.onnx

homr's own decoder copies everything it remembers of a staff for every symbol. This one adds to the same memory, with the same scores."""
import sys

import onnx
from onnx import TensorProto, helper

IN_PLACE = "DecoderMaskedMultiHeadAttention"


def attend_in_place(graph):
    scores_of = {}
    for node in graph.node:
        if node.op_type != "MultiHeadAttention":
            continue
        looks_back = any(attribute.name == "unidirectional" for attribute in node.attribute)
        query, key, value, _, _, _, past_key, past_value = node.input
        heads = helper.make_attribute("num_heads", next(attribute.i for attribute in node.attribute if attribute.name == "num_heads"))
        node.op_type = IN_PLACE
        node.input[:] = [query, key, value, "", "", past_key, past_value, "past_length" if looks_back else "past_length_cross"]
        del node.attribute[:]
        node.attribute.extend([heads, helper.make_attribute("past_present_share_buffer", 1)])
        if any(user.op_type == "Einsum" and node.output[1] in user.input for user in graph.node):
            scores_of[node.output[1]] = node.output[1] + "_scores"
            node.attribute.append(helper.make_attribute("output_qk", 1))
            node.output.append(scores_of[node.output[1]])
    return scores_of


def take_the_scores_from_attention(graph, scores_of):
    for node in [node for node in graph.node if node.op_type == "Einsum"]:
        scaled = next(user for user in graph.node if node.output[0] in user.input)
        for user in graph.node:
            user.input[:] = [scores_of[node.input[1]] if name == scaled.output[0] else name for name in user.input]
        graph.node.remove(node)
        graph.node.remove(scaled)
    del graph.value_info[:]
    graph.value_info.extend(helper.make_tensor_value_info(name, TensorProto.FLOAT, None) for name in scores_of.values())


def remove_unused_nodes(graph):
    def unused():
        used = {name for node in graph.node for name in node.input} | {output.name for output in graph.output}
        return [node for node in graph.node if not used.intersection(node.output)]

    while nodes := unused():
        for node in nodes:
            graph.node.remove(node)


def give_the_lengths(graph):
    graph.node.insert(0, helper.make_node("Cast", ["cache_len"], ["past_length"], to=TensorProto.INT32))
    graph.input.append(helper.make_tensor_value_info("past_length_cross", TensorProto.INT32, [1]))
    for number in range(sum(output.name.startswith("cache_out") for output in graph.output)):
        for memory in [*graph.input, *graph.output]:
            if memory.name in (f"cache_in{number}", f"cache_out{number}"):
                memory.type.tensor_type.shape.dim[2].dim_param = "most_of_the_picture" if number // 2 % 2 else "most_symbols"


model = onnx.load(sys.argv[1])
take_the_scores_from_attention(model.graph, attend_in_place(model.graph))
remove_unused_nodes(model.graph)
give_the_lengths(model.graph)
onnx.save(model, sys.argv[2])
