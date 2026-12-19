"""Extensions Flask tierces branchées sur une Application : la doc de chacune doit rester vraie."""

from flask_cors import CORS

from flask_artisan import Route

SPA = "https://spa.example"


def _preflight(client, path, origin=SPA, method="POST"):
    return client.options(path, headers={"Origin": origin, "Access-Control-Request-Method": method})


def test_flask_cors_repond_aux_requetes_preliminaires_des_routes_artisan(routed_app):
    def declare():
        Route.post("/api/login", lambda: {"ok": True})
        Route.get("/page", lambda: "page")

    app = routed_app(declare)
    CORS(app, origins=[SPA], resources={r"/api/*": {}})
    client = app.test_client()

    ok = _preflight(client, "/api/login")
    assert ok.status_code == 200
    assert ok.headers["Access-Control-Allow-Origin"] == SPA
    assert "POST" in ok.headers["Access-Control-Allow-Methods"]
    # La vraie réponse porte aussi l'en-tête.
    assert (
        client.post("/api/login", headers={"Origin": SPA}).headers["Access-Control-Allow-Origin"]
        == SPA
    )


def test_flask_cors_refuse_les_autres_origines_et_les_autres_chemins(routed_app):
    def declare():
        Route.post("/api/login", lambda: {"ok": True})
        Route.get("/page", lambda: "page")

    app = routed_app(declare)
    CORS(app, origins=[SPA], resources={r"/api/*": {}})
    client = app.test_client()

    assert (
        "Access-Control-Allow-Origin"
        not in _preflight(client, "/api/login", "https://evil.example").headers
    )
    assert "Access-Control-Allow-Origin" not in _preflight(client, "/page", SPA, "GET").headers
