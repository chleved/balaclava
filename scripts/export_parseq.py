"""Export and verify the official PARSeq weights for distribution."""

import argparse
import hashlib
import sys
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
import torch
import yaml


class ImageToLogits(torch.nn.Module):
    def __init__(self, model: torch.nn.Module, tokenizer: object) -> None:
        super().__init__()
        self.model = model
        self.tokenizer = tokenizer

    def forward(self, image: torch.Tensor) -> torch.Tensor:
        # A fixed decoding limit lets the exporter trace every AR step. The
        # refinement mask still excludes all context after the first EOS.
        return self.model(self.tokenizer, image, max_length=self.model.max_label_length)


def rewrite_boolean_where(model: onnx.ModelProto) -> onnx.ModelProto:
    inferred = onnx.shape_inference.infer_shapes(model)
    graph = inferred.graph
    boolean_values = {
        value.name
        for value in (*graph.input, *graph.output, *graph.value_info)
        if value.type.tensor_type.elem_type == onnx.TensorProto.BOOL
    }
    nodes = []
    for node in graph.node:
        if node.op_type != "Where" or node.output[0] not in boolean_values:
            nodes.append(node)
            continue
        condition, yes, no = node.input
        output = node.output[0]
        # ORT's CPU Where supports numeric selections. Boolean selection is
        # equivalent to combining the two values with complementary masks.
        nodes.extend([
            onnx.helper.make_node("Not", [condition], [f"{output}_not"]),
            onnx.helper.make_node("And", [condition, yes], [f"{output}_yes"]),
            onnx.helper.make_node("And", [f"{output}_not", no], [f"{output}_no"]),
            onnx.helper.make_node("Or", [f"{output}_yes", f"{output}_no"], [output]),
        ])
    original = model.graph
    del original.node[:]
    original.node.extend(nodes)
    return model


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path, help="Checkout of baudm/parseq")
    parser.add_argument("weights", type=Path, help="Official parseq-bb5792a6.pt")
    parser.add_argument("output", type=Path)
    parser.add_argument("--autoregressive", action="store_true")
    args = parser.parse_args()

    with args.weights.open("rb") as weights:
        checksum = hashlib.file_digest(weights, "sha256").hexdigest()
        if checksum != "bb5792a68e367476abca029cbf8699abc805f3d3dc7e57aae45c8ec4f7b7cd00":
            parser.error("The weights do not match the official PARSeq release filename")

    sys.path.insert(0, str(args.upstream.resolve()))
    from strhub.data.utils import Tokenizer
    from strhub.models.parseq.model import PARSeq

    with (args.upstream / "configs/charset/94_full.yaml").open(encoding="utf-8") as file:
        tokenizer = Tokenizer(yaml.safe_load(file)["model"]["charset_train"])

    torch.set_num_threads(2)
    torch.backends.mha.set_fastpath_enabled(False)
    model = PARSeq(
        num_tokens=len(tokenizer), max_label_length=25, img_size=(32, 128),
        patch_size=(4, 8), embed_dim=384, enc_num_heads=6, enc_mlp_ratio=4,
        enc_depth=12, dec_num_heads=12, dec_mlp_ratio=4, dec_depth=1,
        decode_ar=args.autoregressive, refine_iters=1, dropout=0.1,
    )
    model.load_state_dict(torch.load(args.weights, map_location="cpu", weights_only=True))
    wrapped = ImageToLogits(model, tokenizer).eval()
    generator = torch.Generator().manual_seed(0)
    image = torch.rand(1, 3, 32, 128, generator=generator) * 2 - 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with torch.no_grad():
        torch.onnx.export(
            wrapped, (image,), str(args.output), input_names=["image"],
            output_names=["logits"], opset_version=17, dynamo=False,
            dynamic_axes={"image": {0: "batch"}, "logits": {0: "batch"}},
        )

    exported = rewrite_boolean_where(onnx.load(args.output))
    onnx.helper.set_model_props(
        exported, {"decode_ar": str(args.autoregressive).lower(), "refine_iters": "1"}
    )
    onnx.checker.check_model(exported)
    onnx.save(exported, args.output)

    settings = ort.SessionOptions()
    settings.intra_op_num_threads = 2
    session = ort.InferenceSession(str(args.output), settings, providers=["CPUExecutionProvider"])
    with torch.inference_mode():
        for batch in (image, torch.rand(2, 3, 32, 128, generator=generator) * 2 - 1):
            expected = model(tokenizer, batch).numpy()
            actual, = session.run(["logits"], {"image": batch.numpy()})
            np.testing.assert_allclose(actual, expected, rtol=2e-4, atol=2e-4)
            np.testing.assert_array_equal(actual.argmax(-1), expected.argmax(-1))

    with args.output.open("rb") as artifact:
        checksum = hashlib.file_digest(artifact, "sha256").hexdigest()
    print(f"Verified ONNX export: {args.output} (SHA-256 {checksum})")


if __name__ == "__main__":
    main()
