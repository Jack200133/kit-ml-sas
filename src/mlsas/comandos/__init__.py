"""Comandos de ``mlsas``, un archivo por grupo.

Cada archivo define ``agregar(sub)``, que registra sus comandos en el analizador de
argumentos. Los módulos pesados (pandas, scikit-learn, saspy) se importan dentro de cada
función: ``mlsas --help`` y el gancho de seguridad deben responder al instante.
"""
