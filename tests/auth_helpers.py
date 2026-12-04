PASSWORD = "a quiet trail after sunset"


def registration(username="sampleuser", **changes):
    return {
        "name": "Sample User", "company": "Sample Commerce", "phone": "+91 98765 43210",
        "username": username, "email": f"{username}@example.test",
        "password": PASSWORD, "confirmPassword": PASSWORD, **changes,
    }


def sign_up(client, username="sampleuser"):
    response = client.post("/api/auth/register", json=registration(username))
    if response.status_code != 201:
        raise AssertionError(f"Account setup failed: {response.status_code} {response.json}")
    return response

