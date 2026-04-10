# Arduino Edge AI Labs

Experimental playground for running Edge AI on Arduino platforms powered by Qualcomm Dragonwing using ExecuTorch and QAIRT

This repository provides early workflows, examples, and setup guides for developers interested in running modern AI workloads directly on-device

The goal is to **unblock experimentation** while tooling and workflows continue to mature upstream

---

## Clone the Repository

This repository includes ExecuTorch as a submodule.

Clone the repository with submodules:

```bash
git clone --recurse-submodules https://github.com/qualcomm/arduino-edge-ai-labs.git
```

## Disclaimer

This repository is **experimental**.
- Setup may require additional manual steps
- APIs and workflows may change
- Instructions may differ from official upstream documentation

This repo exists to **enable developers today** while improvements are pushed upstream to projects like ExecuTorch.

Official ExecuTorch Repository:
https://github.com/pytorch/executorch

## What You Can Do Here

This repository enables experimentation with:

- Edge AI inference on Qualcomm Dragonwing platforms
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
- IQ8
- IQ9

Additional platforms may be added over time.

## Relationship to ExecuTorch

This repository does not modify or replace ExecuTorch.

Instead it provides:

- setup scripts
- platform integration
- experimental workflows

for running ExecuTorch on Arduino platforms powered by Qualcomm Dragonwing.

All core functionality comes from the official ExecuTorch project and this repository uses the official ExecuTorch project as a submodule:

- ExecuTorch: https://github.com/pytorch/executorch

Initialize submodules after cloning (only if you didn't do recurse submodules during clone):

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

*arduino-edge-ai-labs* is licensed under the [BSD-3-clause License](https://spdx.org/licenses/BSD-3-Clause.html). See [LICENSE.txt](LICENSE.txt) for the full license text.
