"""A feed-forward neural network in C, without dependencies."""

from __future__ import annotations

from pathlib import Path

from genii_code.core.models import Manifest, Requirement, Specification
from genii_code.generation.blueprints.base import Blueprint, base_specification, component, component_specs, gap, next_number
from genii_code.generation.render import render_tree
from genii_code.nlp.parser import Parsed

_OTHER_NETWORKS = r"\btransformer|\blstm\b|recurrent|\brnn\b|convolution|\bcnn\b|\bgpt\b|language model|reinforcement|\bgan\b|diffusion|pytorch|tensorflow|\bcuda\b|\bgpu\b"
BUILT = [
    ("Fully connected network with a choice of activations and losses", ("network:gradient", "network:limits")),
    ("Training by backpropagation with the Adam optimiser", ("network:gradient", "network:learning")),
    ("Save and load trained networks", ("network:storage",)),
]
_COVERED = r"back.?prop|gradient|training|inference|predict|activation|relu|sigmoid|tanh|softmax|adam|optimi[sz]er|save|load|serial|loss|cross.?entropy|layers?|test|perceptron"


class NeuralNetworkC(Blueprint):
    id = "neural_network_c"
    title = "Neural network in C"
    root = Path(__file__).parent

    def score(self, parsed: Parsed) -> float:
        fits = parsed.mentions(r"neural network|perceptron|\bmlp\b") and parsed.languages[:1] == ["c"] and not parsed.mentions(_OTHER_NETWORKS)
        return 0.9 if fits else 0.0

    def specify(self, parsed: Parsed) -> Specification:
        import re

        spec = base_specification(parsed, self, "Neural Network in C")
        spec.requirements = [Requirement(id=f"R{i + 1}", text=text, feature="network", tests=list(tests)) for i, (text, tests) in enumerate(BUILT)]
        for item in parsed.items:
            if not re.search(_COVERED, item, re.I):
                spec.requirements.append(gap(next_number(spec), item, "The built-in network has no such part."))
        for language in parsed.languages:
            if language != "c":
                spec.requirements.append(gap(next_number(spec), f"Use {language} for {parsed.role_phrases.get(language, 'a part of the project')}", "The built-in network is written in C only."))
        spec.assumptions = ["Dense layers in double precision, on one processor core.", "The demonstration separates two spirals, because it needs a hidden layer and no data files."]
        spec.components = component_specs(self.manifest(spec))
        spec.languages = ["c"]
        return spec

    def render(self, spec: Specification) -> dict[str, str]:
        return render_tree(self.root / "files", {"title": spec.title, "dist": spec.slug.replace("-", "_")})

    def manifest(self, spec: Specification) -> Manifest:
        network = component("c", "c", "network", "Neural network library", verifies=("network",), verify=["c/build/verify"], bench=["c/build/bench"])
        return Manifest(name=spec.slug, title=spec.title, objective=spec.objective, components=[network], blueprint=self.describe())
