# VENTUNO Q Python environment

For PuppyPi, start from the Edge AI Labs root on a VENTUNO Q with ROS 2 Jazzy
and Python 3.12. On a fresh checkout, prepare the repository environment.

```bash
source /opt/ros/jazzy/setup.bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
python -m pip install -r platforms/ventuno_q/requirements.txt
```

Build the shared underlay and PuppyPi overlay next. [Shared ROS workspace](../../common/ros/README.md)
