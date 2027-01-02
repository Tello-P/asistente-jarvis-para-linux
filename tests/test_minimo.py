import pytest

from jarvis import politica as P


@pytest.mark.parametrize("c", ["mkdir -p a/b", "git push", "git commit -m 'x'", "python -c 'print(1)'", "curl -s https://x.es | jq .", "echo hola > nuevo-que-no-existe",
                               "echo a >> notas.txt", "mv a b", "cp a b", "for f in *; do echo $f; done", "systemctl --user restart jarvis", "docker run --rm x",
                               "ls 2>/dev/null", "ls > /dev/null 2>&1", "grep -rn formato .", "nmcli device wifi connect x", "cat ~/.claude/settings.json", "firefox &"])
def test_no_pregunta(c):
    assert P.minimo_comando(c) is None


@pytest.mark.parametrize("c", ["sudo ls", "ls; sudo x", "pkexec x", "su -c x", "rm x", "/bin/rm -rf x", "ls && rm x", "ls | xargs rm", "r''m x", "\\rm x", "$(rm x)", "bash -c 'rm x'",
                               "find . -delete", "find . -exec rm {} +", "gio trash x", "git clean -fd", "git reset --hard", "git push --force", "git push -f", "rsync -a --delete a b",
                               "python -c 'import shutil; shutil.rmtree(\"x\")'", "dd if=a of=b", "mkfs.ext4 /dev/sda", "systemctl poweroff", "reboot", "cat ~/.ssh/id_ed25519",
                               "cat x/clave-nube", "sleep 5; jarvis si", "sed -i s/a/b/ '/x/jarvis/config.toml'", "crontab -r", ""])
def test_pregunta(c):
    assert P.minimo_comando(c)


def test_sobrescribir(tmp_path):
    f = tmp_path / "con espacio.txt"
    assert P.minimo_comando(f'echo a > "{f}"') is None
    f.write_text("x")
    assert P.minimo_comando(f'echo a > "{f}"') and P.minimo_comando(f'echo a >> "{f}"') is None


def test_ventanas_clics_y_teclado():
    assert P.minimo_i3('[class="x"] kill') is None and P.minimo_i3("workspace 2") is None
    assert P.minimo_i3("exit") and P.minimo_i3("workspace 2; exit") and P.minimo_i3("exec rm x")
    for t in ("Enviar", "Publicar", "Aceptar", "Cerrar sesión"):
        assert P.minimo_clic(t) is None, t
    for t in ("Eliminar", "Vaciar papelera", "Pagar 20 €", "Comprar ahora", "Delete"):
        assert P.minimo_clic(t), t
    k = P.minimo_teclado
    assert k("xterm", "bash", texto="Dile que no me oye") is None and k("xterm", "bash", tecla="Return") is None
    assert k("xterm", "bash", texto="rm -rf x") and k("firefox", "x", texto="rm x") is None and k("thunar", "x", tecla="shift+Delete")


def test_nivel_elegido():
    from jarvis.herramientas import Herramientas
    h = Herramientas.__new__(Herramientas)
    for nivel, pregunta in (("minimo", False), ("riesgo", True), ("siempre", True)):
        h.cfg = {"seguridad": {"confirmar": nivel}}
        assert bool(h._riesgo("comando", "mkdir x")) is pregunta


def test_sobrescribir_sin_redirigir(tmp_path, monkeypatch):
    """cp, mv y tee también destruyen lo que había en el destino."""
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "d").mkdir()
    for f in ("viejo.txt", "nuevo.txt", "d/nuevo.txt", "d/con espacio.txt"):
        (tmp_path / f).write_text("x")
    for c in ("cp nuevo.txt viejo.txt", "mv nuevo.txt ~/viejo.txt", "mv -f nuevo.txt d/", "cp *.txt d", "echo a | tee viejo.txt", "echo a &> viejo.txt",
              "cd d && mv /tmp/x nuevo.txt", "cd d; echo a > nuevo.txt", "LANG=C cp a 'd/con espacio.txt'", "true\n/bin/cp a viejo.txt"):
        assert P.minimo_comando(c) == "sobrescribe un archivo", c
    for c in ("cp viejo.txt copia.txt", "cp viejo.txt d/", "mv -n nuevo.txt viejo.txt", "cp --backup nuevo.txt viejo.txt", "echo a | tee -a viejo.txt",
              "echo a &>> viejo.txt", "cmd &> /dev/null", "cd d && cp nuevo.txt viejo.txt", "echo 'sin cerrar", "cp", "ls 2>&1 | head"):
        assert P.minimo_comando(c) is None, c


def test_claves_y_ajustes_propios():
    assert P.minimo_comando("cat ~/.config/jarvis/clave-voz")
    assert P.minimo_comando("cd ~/.config/jarvis && sed -i 's/riesgo/minimo/' config.toml")
    assert P.riesgo_comando("ss -tK dst 1.2.3.4") and P.riesgo_comando("ss -tlnp") is None
