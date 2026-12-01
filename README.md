# Edge AI Labs

Experimental playground for running Edge AI on platforms powered by Qualcomm Chipsets

This repository provides early workflows, examples, and setup guides for developers interested in running modern AI workloads directly on-device

---

## Clone the Repository

This repository includes ExecuTorch as a submodule.

Clone the repository with submodules:

```bash
git clone --recurse-submodules https://github.com/qualcomm/edge-ai-labs.git
```

## Disclaimer

This repository is **experimental**.
- Setup may require additional manual steps
- APIs and workflows may change
- Instructions may differ from official upstream documentation

This repo exists to **enable developers today** while improvements are pushed upstream to projects.

## What You Can Do Here

This repository enables experimentation with:

- Edge AI inference on Qualcomm Dragonwing and Snapdragon platforms
- ExecuTorch workflows
- QAIRT (Qualcomm AI Runtime)
- Vision models
- LLMs and VLMs
- On-device robotics and spatial reasoning experiments
- Remote Procedure call (RPC) workflows outside of the Arduino App Lab environment

## Target Platforms

This repo focuses on the **Arduino ecosystem** but workflows work for any chipset under Dragonwing Family, including:
- Arduino UNO Q
- Arduino VENTUNO Q
- Snapdragon X Elite

Additional platforms may be added over time.

```bash
git submodule update --init --recursive
```

## Branches

**main**: Primary development branch. Contributors should develop submissions based on this branch, and submit pull requests to this branch.

## Development

How to develop new features/fixes for the software. Maybe different than "usage". Also provide details on how to contribute via a [CONTRIBUTING.md file](CONTRIBUTING.md).

## Getting in Contact

How to contact maintainers. E.g. GitHub Issues, GitHub Discussions could be indicated for many cases. However a mail list or list of Maintainer e-mails could be shared for other types of discussions. E.g.

* [Report an Issue on GitHub](../../issues)

## License

*edge-ai-labs* is licensed under the [BSD-3-clause License](https://spdx.org/licenses/BSD-3-Clause.html). See [LICENSE.txt](LICENSE.txt) for the full license text.
