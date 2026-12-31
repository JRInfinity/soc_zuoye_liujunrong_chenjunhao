import argparse
import random
import struct
from pathlib import Path

DIM = 16
ELEMENTS = DIM * DIM


def write_inputs(path, seed=2601213380):
    rng = random.Random(seed)
    values = [rng.randint(-128, 127) for _ in range(3 * ELEMENTS)]
    path.write_bytes(struct.pack(f"{len(values)}b", *values))


def verify_outputs(input_file, output_file):
    weights, x0, x1 = struct.iter_unpack(f"{ELEMENTS}b", input_file.read_bytes())
    found = struct.unpack(f"<{2 * ELEMENTS}i", output_file.read_bytes())
    expected = []
    for inputs in (x0, x1):
        for row in range(DIM):
            for column in range(DIM):
                expected.append(sum(
                    inputs[row * DIM + k] * weights[k * DIM + column]
                    for k in range(DIM)
                ))
    for index, (actual, reference) in enumerate(zip(found, expected)):
        if actual != reference:
            tile, element = divmod(index, ELEMENTS)
            row, column = divmod(element, DIM)
            raise ValueError(f"Y{tile}[{row},{column}] = {actual}, expected {reference}")
    return len(expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--seed", type=int, default=2601213380)
    args = parser.parse_args()
    write_inputs(args.input, args.seed)
