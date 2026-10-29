"""Configuração comum dos testes (pytest).

Os módulos do Googol importam-se uns aos outros pelo nome (ex.: ``import config``),
tal como quando correm a partir de ``googol/``. Por isso essa pasta é acrescentada
ao ``sys.path`` antes de os testes importarem qualquer módulo.
"""
import os
import sys

GOOGOL_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "googol")
sys.path.insert(0, GOOGOL_DIR)
