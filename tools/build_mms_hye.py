"""Rebuild the small Armenian MMS ONNX graph. Requires onnx 1.17 and the pinned source files."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path

import onnx
from google.protobuf.internal.decoder import _DecodeVarint
from google.protobuf.internal.encoder import _VarintBytes
from onnx import TensorProto, helper


def fields(data, start, end):
    """Yield field id, encoded start, payload start, and exclusive end in the source protobuf."""
    while start < end:
        tag, pos = _DecodeVarint(data, start)
        wire = tag & 7
        if wire == 2:
            length, pos = _DecodeVarint(data, pos)
            stop = pos + length
        elif wire == 0:
            _, stop = _DecodeVarint(data, pos)
        else:
            stop = pos + {1: 8, 5: 4}[wire]
        yield tag >> 3, start, pos, stop
        start = stop


def message(field, payload):
    return _VarintBytes(field * 8 + 2) + _VarintBytes(len(payload)) + payload


def reference(tensor, filename, offset, length):
    tensor.data_location = TensorProto.EXTERNAL
    for key, value in dict(location=filename, offset=offset, length=length).items():
        tensor.external_data.add(key=key, value=str(value))


def graph_with_external_weights(data):
    # Preserve the original byte offsets so a browser can reuse the published Q4 file.
    model = bytearray()
    for field, start, pos, end in fields(data, 0, len(data)):
        if field != 7:  # ModelProto.graph
            model.extend(data[start:end])
            continue
        graph = bytearray()
        for kind, s, p, e in fields(data, pos, end):
            if kind != 5:  # GraphProto.initializer
                graph.extend(data[s:e])
                continue
            tensor = bytearray()
            external = None
            for k, ts, tp, te in fields(data, p, e):
                if k == 9 and te - tp >= 1024:  # TensorProto.raw_data
                    external = tp, te - tp
                else:
                    tensor.extend(data[ts:te])
            init = TensorProto.FromString(bytes(tensor))
            if external:
                reference(init, "base-q4.onnx", *external)
            graph.extend(message(kind, init.SerializeToString()))
        model.extend(message(field, graph))
    return onnx.ModelProto.FromString(bytes(model))


def browser_package(model, destination):
    """Serialize inline raw_data as a recipe of small literals and pinned file slices."""
    literals = bytearray()
    parts = []
    def literal(payload):
        if not payload:
            return
        offset = len(literals)
        literals.extend(payload)
        if parts and parts[-1][0] == 0:
            parts[-1][2] += len(payload)
        else:
            parts.append([0, offset, len(payload)])
    def header(field, length):
        return _VarintBytes(field * 8 + 2) + _VarintBytes(length)
    tensors = []
    for t in model.graph.initializer:
        if not t.external_data:
            tensors.append((message(5, t.SerializeToString()), None))
            continue
        ref = {item.key: item.value for item in t.external_data}
        t.ClearField("external_data")
        t.ClearField("data_location")
        length = int(ref["length"])
        prefix = t.SerializeToString() + header(9, length)
        tensors.append((header(5, len(prefix) + length) + prefix,
                        [1 if ref["location"] == "base-q4.onnx" else 2, int(ref["offset"]), length]))
    del model.graph.initializer[:]
    graph = model.graph.SerializeToString()
    model.ClearField("graph")
    length = len(graph) + sum(len(prefix) + (ref[2] if ref else 0) for prefix, ref in tensors)
    literal(model.SerializeToString() + header(7, length) + graph)
    for prefix, ref in tensors:
        literal(prefix)
        if ref:
            parts.append(ref)
    (destination / "graph.bin").write_bytes(literals)
    (destination / "parts.json").write_text(json.dumps(parts, separators=(",", ":")))


def partition(model, destination):
    # Keep peak WASM memory bounded by loading six encoder layers at a time.
    nodes = list(model.graph.node)
    cuts = [0]
    for layer in range(6, 48, 6):
        cuts.append(next(i for i,n in enumerate(nodes) if f"/encoder/layers.{layer}/" in n.name))
    cuts.append(len(nodes))
    values = {v.name:v for v in [*model.graph.value_info, *model.graph.input, *model.graph.output]}
    initial = {v.name:v for v in model.graph.initializer}
    last_use = {}
    for index,(start,end) in enumerate(zip(cuts, cuts[1:])):
        group = nodes[start:end]
        needed = {x for n in group for x in n.input if x}
        made = {x for n in group for x in n.output}
        later = {x for n in nodes[end:] for x in n.input} | {"logits"}
        inputs = sorted(needed - made - initial.keys())
        outputs = sorted(made & later)
        last_use.update({name: index for name in inputs})
        graph = helper.make_graph(group, f"mms-{index}", [values[x] for x in inputs],
                                  [values[x] for x in outputs], [initial[x] for x in sorted(needed & initial.keys())])
        part = helper.make_model(graph, opset_imports=model.opset_import, ir_version=model.ir_version)
        folder = destination / str(index)
        folder.mkdir(exist_ok=True)
        browser_package(part, folder)
    (destination / "last-use.json").write_text(json.dumps(last_use, sort_keys=True))


def build(source, destination):
    for name, digest in [
        ("vocab.json", "0375a07a977a599040a7ff333b6974996965cd93754020619518c15db7691f01"),
        ("base-q4.onnx", "95ca9a24a861f980947b54ef6fef1e663b66e2c003df063d7d3392e545706a60"),
        ("hye.safetensors", "bb5fb9d584abf90514d615ae378c707c8dc3996d1e4260c5a3439284126ce912"),
    ]:
        with (source / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Unexpected source file: " + name)
    with (source / "base-q4.onnx").open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        model = graph_with_external_weights(data)
    with (source / "hye.safetensors").open("rb") as stream:
        length = int.from_bytes(stream.read(8), "little")
        adapter = json.loads(stream.read(length))
    adapter.pop("__metadata__", None)
    for key, info in adapter.items():
        assert info["dtype"] == "F32"
        tensor = model.graph.initializer.add(name="hye." + key, data_type=TensorProto.FLOAT)
        tensor.dims.extend(info["shape"])
        lo, hi = info["data_offsets"]
        reference(tensor, "hye.safetensors", 8 + length + lo, hi - lo)

    nodes = []
    used = set()
    for node in model.graph.node:
        if "/adapter_layer/" in node.name or node.name.startswith("/lm_head/"):
            if node.op_type == "MatMulNBits":
                key = node.name.strip("/").rsplit("/", 1)[0].replace("/", ".") + ".weight"
                weight = "hye." + key
                nodes.append(helper.make_node("Transpose", [weight], [weight + ".T"], perm=[1, 0]))
                nodes.append(helper.make_node("MatMul", [node.input[0], weight + ".T"], list(node.output)))
                used.add(key)
                continue
            for i, name in enumerate(node.input):
                if name in adapter:
                    node.input[i] = "hye." + name
                    used.add(name)
        nodes.append(node)
    if used != set(adapter):
        raise ValueError(f"Unmatched Armenian adapter tensors: {used ^ set(adapter)}")
    del model.graph.node[:]
    model.graph.node.extend(nodes)
    inputs = {name for node in nodes for name in node.input}
    keep = [tensor for tensor in model.graph.initializer if tensor.name in inputs]
    del model.graph.initializer[:]
    model.graph.initializer.extend(keep)
    vocab = json.loads((source / "vocab.json").read_text(encoding="utf8"))["hye"]
    tokens = sorted(vocab, key=vocab.get)
    assert [vocab[t] for t in tokens] == list(range(adapter["lm_head.bias"]["shape"][0]))
    model.graph.output[0].type.tensor_type.shape.dim[-1].dim_value = len(tokens)
    destination.mkdir(parents=True, exist_ok=True)
    partition(model, destination)
    (destination / "tokens.json").write_text(json.dumps(tokens, ensure_ascii=False), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    build(args.source, args.destination)
