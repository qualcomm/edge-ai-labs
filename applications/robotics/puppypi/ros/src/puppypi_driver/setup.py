from glob import glob

from setuptools import find_packages, setup

package_name = 'puppypi_driver'

setup(
    name=package_name,
    version='0.0.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
    ],
    # roslibpy is pip-installed into the repo .venv (see puppypi/README.md),
    # together with autobahn<25 for the system Twisted.
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='arduino',
    maintainer_email='d.johnson1612@icloud.com',
    description='ROS 2 driver for the Hiwonder PuppyPi Pro via rosbridge',
    license='MIT',
    extras_require={
        'test': [
            'pytest',
        ],
    },
    entry_points={
        'console_scripts': [
            'puppypi_driver = puppypi_driver.driver_node:main',
        ],
    },
)
