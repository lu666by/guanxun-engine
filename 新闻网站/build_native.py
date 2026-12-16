"""Build the optional C++ extension in place with a C++17 toolchain."""
import os
from pathlib import Path
from setuptools import setup, Extension
from Cython.Build import cythonize

os.chdir(Path(__file__).resolve().parent)
flags = ['/std:c++17', '/fp:precise'] if os.name == 'nt' else ['-std=c++17', '-ffp-contract=off']
extension = Extension('gx_native', ['gx_native.pyx'], depends=['gx_core.hpp'],
                      language='c++', extra_compile_args=flags)
setup(name='guanxun-native', ext_modules=cythonize([extension], language_level=3))
