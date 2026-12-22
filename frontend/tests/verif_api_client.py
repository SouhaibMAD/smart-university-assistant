"""Vérification locale de frontend/api_client.py, sans serveur (requests simulé).

Usage, depuis la racine du dépôt :
    python frontend/tests/verif_api_client.py
Prouve que chaque cas d'erreur devient une ApiError avec le bon message et le bon code.
"""

import sys
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import api_client  # noqa: E402
from api_client import ApiError  # noqa: E402


def fake_response(status: int, body=None, text: str | None = None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    if body is not None:
        import json

        resp._content = json.dumps(body).encode()
    else:
        resp._content = (text or "").encode()
    return resp


def expect_error(name, side_effect=None, response=None, message=None, status="absent"):
    target = mock.patch(
        "api_client.requests.request", side_effect=side_effect, return_value=response
    )
    with target:
        try:
            api_client.list_conversations("t")
        except ApiError as err:
            ok = err.message == message and err.status_code == status
            print(
                f"[{'OK' if ok else 'ÉCHEC'}] {name} -> ApiError({err.message!r}, "
                f"{err.status_code})"
            )
            return ok
        except Exception as exc:  # noqa: BLE001
            print(f"[ÉCHEC] {name} -> exception non convertie : {type(exc).__name__}")
            return False
    print(f"[ÉCHEC] {name} -> aucune exception")
    return False


def check_ok(name, response, expected, call=lambda: api_client.list_conversations("t")):
    with mock.patch("api_client.requests.request", return_value=response) as req:
        result = call()
    ok = result == expected
    print(f"[{'OK' if ok else 'ÉCHEC'}] {name} -> {result!r}")
    return ok, req


LLM_DOWN = "Le service de génération est momentanément indisponible."


def main() -> int:
    results = [
        expect_error(
            "Réseau coupé",
            side_effect=requests.ConnectionError("refusé"),
            message=api_client.UNREACHABLE_MESSAGE,
            status=None,
        ),
        expect_error(
            "Délai dépassé",
            side_effect=requests.ReadTimeout("lent"),
            message=api_client.TIMEOUT_MESSAGE,
            status=None,
        ),
        expect_error(
            "401 avec detail",
            response=fake_response(401, {"detail": "Token invalide ou expiré."}),
            message="Token invalide ou expiré.",
            status=401,
        ),
        expect_error(
            "401 sans detail",
            response=fake_response(401, {}),
            message="Session expirée ou identifiants invalides.",
            status=401,
        ),
        expect_error(
            "409 doublon",
            response=fake_response(409, {"detail": "Ce document existe déjà : x.txt"}),
            message="Ce document existe déjà : x.txt",
            status=409,
        ),
        expect_error(
            "422 avec detail en LISTE",
            response=fake_response(422, {"detail": [{"type": "string_too_short"}]}),
            message="Données invalides.",
            status=422,
        ),
        expect_error(
            "503", response=fake_response(503, {"detail": LLM_DOWN}), message=LLM_DOWN, status=503
        ),
        expect_error(
            "500 sans JSON",
            response=fake_response(500, text="Internal Server Error"),
            message=api_client.SERVER_ERROR_MESSAGE,
            status=500,
        ),
        expect_error(
            "502 detail vide",
            response=fake_response(502, {"detail": "  "}),
            message=api_client.SERVER_ERROR_MESSAGE,
            status=502,
        ),
        expect_error(
            "200 non JSON",
            response=fake_response(200, text="<html>"),
            message=api_client.UNREADABLE_MESSAGE,
            status=200,
        ),
    ]
    ok, _ = check_ok(
        "204 (suppression) -> None",
        fake_response(204),
        None,
        lambda: api_client.delete_conversation("t", 1),
    )
    results.append(ok)
    ok, req = check_ok("200 JSON -> liste", fake_response(200, [{"id": 1}]), [{"id": 1}])
    results.append(ok)
    headers_ok = req.call_args.kwargs["headers"] == {"Authorization": "Bearer t"}
    timeout_ok = req.call_args.kwargs["timeout"] == api_client.TIMEOUT == 60
    print(f"[{'OK' if headers_ok else 'ÉCHEC'}] En-tête Authorization: Bearer <token>")
    print(f"[{'OK' if timeout_ok else 'ÉCHEC'}] Timeout standard = 60 s")
    results += [headers_ok, timeout_ok]
    created = fake_response(201, {"id": 3})
    with mock.patch("api_client.requests.request", return_value=created) as req:
        api_client.upload_document("t", "a.txt", b"abc", "text/plain")
    up_ok = req.call_args.kwargs["timeout"] == 180 and req.call_args.kwargs["files"] == {
        "file": ("a.txt", b"abc", "text/plain")
    }
    print(f"[{'OK' if up_ok else 'ÉCHEC'}] Upload : champ multipart `file` et timeout 180 s")
    results.append(up_ok)
    with mock.patch("api_client.requests.get", side_effect=requests.ConnectionError()):
        h_ok = api_client.health() is False
    print(f"[{'OK' if h_ok else 'ÉCHEC'}] health() renvoie False si le serveur est arrêté")
    results.append(h_ok)
    print(f"\n{sum(results)}/{len(results)} vérifications réussies.")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
