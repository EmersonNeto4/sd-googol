"""Servidor Web do Googol (Meta 2): frontend FastAPI e integrações REST externas.

O servidor Web é mais um cliente da Gateway, por gRPC: nunca fala diretamente
com os barrels nem com a Queue. As integrações com serviços externos (GitHub,
OpenRouter) ficam em módulos próprios, sem depender do FastAPI, para poderem
ser testadas sozinhas.
"""
