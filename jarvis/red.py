"""Peticiones a las API de internet con la conexión abierta: cada paso se ahorra el saludo TCP y TLS (0,1-0,3 s)."""
import requests


class Red:
    def __init__(self):
        self.s = None

    def post(self, url, **k):
        """Como requests.post. Una conexión guardada puede haberla cerrado el servidor: entonces se repite una vez con otra."""
        vieja = self.s
        self.s = s = vieja or requests.Session()
        try:
            return s.post(url, **k)
        except requests.ConnectionError as e:
            if not vieja or isinstance(e, requests.Timeout):
                raise
            self.s = s = requests.Session()
            return s.post(url, **k)


RED = Red()
