import numpy as np
import pytest

pytest.importorskip("sklearn")
from jarvis import entrena as E


def test_elige_el_umbral_mas_sensible_sin_pasarse():
    s = np.zeros(45000 * 4)             # 4 horas
    s[1000] = 0.99; s[50000] = 0.65; s[90000] = 0.65; s[130000] = 0.65
    assert E.elige_umbral(s) == (0.7, pytest.approx(0.25))
    assert E.elige_umbral(np.ones(45000).reshape(-1, 50)[:, :1].repeat(50, 1).ravel() * np.tile([1] + [0] * 49, 900)) == (None, None)


def test_aprende_a_separar():
    r = np.random.default_rng(0)
    banco = r.standard_normal((30000, 96)).astype(np.float32)
    marca = np.zeros(16 * 96, np.float32); marca[:200] = 2.5
    pos = r.standard_normal((150, 16 * 96)).astype(np.float32) + marca
    red = E.ajusta(pos[:100], r.standard_normal((200, 16 * 96)).astype(np.float32), banco)
    assert E.puntua(red, pos[100:]).mean() > 0.9 and E.recorre(red, banco[:5000]).mean() < 0.05


def test_varia_conserva_formato():
    x = E.varia(np.full(16000, 9000, np.int16), np.zeros(80000, np.int16), np.random.default_rng(1))
    assert x.dtype == np.int16 and len(x) == 40000 and abs(x).max() > 1000
