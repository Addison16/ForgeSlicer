"""Local OIDC fixtures for self-hosted ChatGPT plan sign-in. No real account required."""

import asyncio
import base64
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from app import chatgpt, store

CLIENT = "oaiapp_example"
APP = "http://192.168.1.5:8486"


class SignIn(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.public = dict(
            json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(cls.signer.public_key())),
            alg="RS256",
            kid="one",
            use="sig",
        )

    def setUp(self):
        self.enterContext(patch.dict(os.environ, FORGESLICE_PUBLIC_URL="", CHATGPT_PLAN_CLIENT_ID=""))
        self.enterContext(
            patch.object(store, "DATA", Path(self.enterContext(tempfile.TemporaryDirectory())))
        )
        self.enterContext(
            patch.multiple(chatgpt, _pending={}, _lock=asyncio.Lock(), _request=self.endpoint)
        )
        store.init()
        self.claims = {}
        self.scopes = chatgpt._SCOPE
        self.grants = []
        self.revoked = []

    async def endpoint(self, url, form=None):
        if url == chatgpt.ISSUER + "/.well-known/openid-configuration":
            data = dict(
                issuer=chatgpt.ISSUER,
                jwks_uri=chatgpt.ISSUER + "/keys",
                revocation_endpoint=chatgpt.ISSUER + "/revoke",
            )
        elif url == chatgpt.ISSUER + "/keys":
            data = {"keys": [self.public]}
        elif url == chatgpt.ISSUER + "/revoke":
            self.revoked.append(form)
            data = {}
        else:
            self.assertEqual(url, chatgpt.ISSUER + "/api/accounts/oauth/token")
            self.assertEqual(form["client_id"], CLIENT)
            self.assertEqual(form["resource"], chatgpt.RESOURCE)
            self.grants.append(form)
            if form["grant_type"] == "refresh_token":
                await asyncio.sleep(0.02)
                data = dict(access_token="rotated-access", refresh_token="rotated-refresh")
            else:
                identity = jwt.encode(
                    self.claims, self.signer, headers={"kid": "one"}, algorithm="RS256"
                )
                data = dict(
                    access_token="original-access",
                    refresh_token="original-refresh",
                    scope=self.scopes,
                    id_token=identity,
                )
            data.update(expires_in=3600, token_type="Bearer")
        return httpx.Response(200, json=data, request=httpx.Request("GET", url))

    def start(self, existing="", origin=APP):
        response = chatgpt.begin("browser", origin, existing)
        params = dict(parse_qsl(urlsplit(response["url"]).query))
        self.claims = dict(
            sub="user1",
            iss=chatgpt.ISSUER,
            exp=time.time() + 300,
            aud=CLIENT,
            nonce=params["nonce"],
            email="operator@example.com",
        )
        query = dict(state=params["state"], code="single-use")
        if params["client_id"] == "dynamic_agent_client":
            query.update(client_id=CLIENT)
        return params, params["redirect_uri"] + "?" + urlencode(query)

    async def test_phone_signin_renewal_and_revocation(self):
        params, callback = self.start()
        self.assertEqual(params["redirect_uri"], "http://127.0.0.1:1455/auth/callback")
        self.assertEqual(params["agent_name_hint"], "ForgeSlice")
        self.assertEqual(params["code_challenge_method"], "S256")
        self.assertNotIn("code_verifier", params)
        for session, address in (
            ("different", callback),
            ("browser", callback.replace("1455", "1456")),
            ("browser", callback + "&state=duplicate"),
        ):
            with self.assertRaises(chatgpt.Problem):
                await chatgpt.finish(session, address, lambda: True)
        self.assertFalse(self.grants)
        result = await chatgpt.finish("browser", callback.removeprefix("http://"), lambda: True)
        key = result["account"]
        self.assertTrue(result["welcome"])
        self.assertTrue(result["accounts"][0]["connected"])
        self.assertNotIn("original", json.dumps(result))
        self.assertNotIn("original", json.dumps(store.records("chatgpt")))
        self.assertEqual((store.DATA / "monitor.key").stat().st_mode & 0o777, 0o600)
        grant = self.grants[0]
        digest = hashlib.sha256(grant["code_verifier"].encode()).digest()
        self.assertEqual(base64.urlsafe_b64encode(digest).decode().rstrip("="), params["code_challenge"])
        with self.assertRaises(chatgpt.Problem):
            await chatgpt.finish("browser", callback, lambda: True)
        self.assertEqual(await chatgpt.access(key), "original-access")
        store.put("chatgpt", dict(chatgpt.require(key), expires=time.time() + 10))
        self.assertEqual(
            await asyncio.gather(*(chatgpt.access(key) for _ in range(4))), ["rotated-access"] * 4
        )
        self.assertEqual(len(self.grants), 2)
        self.assertEqual(self.grants[-1]["refresh_token"], "original-refresh")
        self.assertTrue(await chatgpt.disconnect(key))
        self.assertEqual(self.revoked[0]["token"], "rotated-refresh")
        self.assertNotIn("identity", store.get("chatgpt", key))
        with self.assertRaises(chatgpt.Problem):
            await chatgpt.access(key)
        again, address = self.start(key)
        self.assertNotIn("agent_name_hint", again)
        self.assertEqual(again["client_id"], CLIENT)
        self.assertEqual(again["ext_agent_host_id"], params["ext_agent_host_id"])
        result = await chatgpt.finish("browser", address, lambda: True)
        self.assertFalse(result["welcome"])

    async def test_identity_claims_and_session_must_match(self):
        for change in (
            dict(iss="https://other"),
            dict(aud="other"),
            dict(nonce="bad"),
            dict(exp=1),
            dict(azp="other"),
            dict(sub=""),
        ):
            _, address = self.start()
            self.claims.update(change)
            with self.assertRaises(chatgpt.Problem):
                await chatgpt.finish("browser", address, lambda: True)
            self.assertEqual(chatgpt.accounts(), [])
        _, address = self.start()
        with self.assertRaises(chatgpt.Problem):
            await chatgpt.finish("browser", address, lambda: False)
        self.assertEqual(chatgpt.accounts(), [])

    async def test_direct_signin_and_no_permission_does_not_enable_plan(self):
        self.scopes = "openid profile email"
        params, address = self.start(origin="http://127.0.0.1:8486")
        self.assertEqual(params["redirect_uri"], "http://127.0.0.1:8486/auth/callback")
        result = await chatgpt.finish("browser", address, lambda: True)
        self.assertFalse(result["accounts"][0]["connected"])
        with self.assertRaises(chatgpt.Problem):
            await chatgpt.access(result["account"])
        params, address = self.start(result["account"])
        self.assertEqual(params["prompt"], "consent")
        self.claims.update(sub="somebody_else")
        with self.assertRaises(chatgpt.Problem):
            await chatgpt.finish("browser", address, lambda: True)
        self.assertEqual(store.get("chatgpt", result["account"])["subject"], "user1")

    async def test_registered_callback_only_for_configured_origin(self):
        with patch.dict(
            os.environ, FORGESLICE_PUBLIC_URL="https://forge.test", CHATGPT_PLAN_CLIENT_ID=CLIENT
        ):
            params, address = self.start(origin="https://forge.test")
            self.assertEqual(params["redirect_uri"], "https://forge.test/auth/callback")
            self.assertEqual(params["client_id"], CLIENT)
            result = await chatgpt.finish("browser", address, lambda: True)
            self.assertTrue(result["accounts"][0]["web"])
            params, _ = self.start(origin="https://untrusted.test")
            self.assertEqual(params["redirect_uri"], "http://127.0.0.1:1455/auth/callback")
