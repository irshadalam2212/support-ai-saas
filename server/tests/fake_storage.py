"""A stand-in for Supabase Storage that records requests and answers like the real service."""

import json

import httpx


class FakeStorage:
    """Records requests and answers them like Supabase Storage."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.objects: dict[str, bytes] = {}
        self.buckets: set[str] = set()
        self.fail_with: int | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_with:
            return httpx.Response(self.fail_with, json={"message": "secret/path/details"})
        path = request.url.path.removeprefix("/storage/v1")
        if request.method == "POST" and path.startswith("/object/sign/"):
            return httpx.Response(200, json={"signedURL": f"{path}?token=abc"})
        if request.method == "POST" and path.startswith("/object/"):
            key = path.removeprefix("/object/")
            if key in self.objects:
                return httpx.Response(400, json={"statusCode": "409", "error": "Duplicate"})
            self.objects[key] = request.content
            return httpx.Response(200, json={"Key": key})
        if request.method == "GET" and path.startswith("/object/authenticated/"):
            key = path.removeprefix("/object/authenticated/")
            if key not in self.objects:
                return httpx.Response(400, json={"statusCode": "404", "error": "not_found", "message": "Object not found"})
            return httpx.Response(200, content=self.objects[key])
        if request.method == "DELETE" and path.startswith("/object/"):
            bucket = path.removeprefix("/object/")
            for prefix in json.loads(request.content)["prefixes"]:
                self.objects.pop(f"{bucket}/{prefix}", None)
            return httpx.Response(200, json=[])
        if path.startswith("/bucket"):
            name = path.removeprefix("/bucket").strip("/")
            if request.method == "GET":
                return httpx.Response(200, json={"id": name}) if name in self.buckets else httpx.Response(
                    400, json={"statusCode": "404", "error": "Bucket not found", "message": "Bucket not found"}
                )
            body = json.loads(request.content)
            self.buckets.add(body["id"])
            return httpx.Response(200, json={"name": body["id"]})
        return httpx.Response(500)
