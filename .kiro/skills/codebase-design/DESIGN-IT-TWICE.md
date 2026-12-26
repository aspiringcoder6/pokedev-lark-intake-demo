# Design It Twice

Frame the problem with the interface constraints, dependency categories in [DEEPENING.md](DEEPENING.md), and a realistic caller example. Work through several distinct alternatives in the current turn: a small interface, a flexible one, one optimized for the common case, and ports and adapters if an external dependency needs a seam.

For each alternative, explain entry points, invariants and failure modes, caller example, what complexity the interface hides, and how the dependency is tested. Compare depth, locality, and seam placement. Recommend a design with evidence, and preserve important trade-offs in `documents/design.md` if the current step calls for a design document.
