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
```bash
git submodule update --init --recursive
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

This repository provides workflows targeting Qualcomm platforms, including:
- Arduino UNO Q
- Arduino VENTUNO Q
- Snapdragon X Elite

Additional platforms may be added over time.

## Contributing

Contributions to Edge AI Labs are welcome, including new model deployment recipes, backend integrations, platform support, and optimization techniques.

Developers should follow the existing repository structure

See [CONTRIBUTING.md file](CONTRIBUTING.md) for contribution guidelines

## Getting in Contact

For questions, feature requests, bug reports, or techincal discussions, use the following channels:

* [GitHub Issues](../../issues)
* [Qualcomm Developer Discord](https://discord.gg/wDEFuYDKtu)

## License

*edge-ai-labs* is licensed under the [BSD-3-clause License](https://spdx.org/licenses/BSD-3-Clause.html). See [LICENSE.txt](LICENSE.txt) for the full license text.
