"""Tests for registration, login, protected pages and logout."""
from app.models import Farmer, User
from tests.conftest import login, register_farmer


# ---- Registration -----------------------------------------------------

def test_farmer_can_register(app, client):
    response = register_farmer(client, email=" Jane@Example.com ")

    # 302 = a redirect; here, to the farmer login page.
    assert response.status_code == 302
    assert response.headers["Location"] == "/auth/login/farmer"
    # Reading the database directly needs an app context.
    with app.app_context():
        user = User.query.one()
        assert user.email == "jane@example.com"          # spaces and capitals tidied
        assert user.farmer is not None                   # a Farmer row was created too
        assert user.password_hash.startswith("$2b$")     # bcrypt's signature
        assert "password123" not in user.password_hash   # the real password is not stored


def test_duplicate_email_is_rejected_whatever_the_capitals(app, client):
    register_farmer(client, email="jane@example.com")
    response = register_farmer(client, email="JANE@example.com")

    assert b"An account with this email already exists." in response.data
    with app.app_context():
        assert User.query.count() == 1

def farm_data(**changes):
    """A complete registration form, with any boxes changed."""
    data = {"name": "Jane", "email": "jane@example.com", "phone": "", "location_name": "Kwetu Farm, Thika",
            "latitude": "", "longitude": "", "password": "password123", "confirm_password": "password123"}
    return {**data, **changes}


def test_registration_saves_the_farm_name_and_location(app, client):
    client.post("/auth/register", data=farm_data(latitude="-1.0332", longitude="37.0693"))
    with app.app_context():
        farmer = Farmer.query.one()
        assert farmer.location_name == "Kwetu Farm, Thika"
        assert (farmer.latitude, farmer.longitude) == (-1.0332, 37.0693)


def test_the_location_is_optional_but_the_farm_name_is_not(app, client):
    client.post("/auth/register", data=farm_data())
    with app.app_context():
        farmer = Farmer.query.one()
        assert farmer.location_name == "Kwetu Farm, Thika"
        assert farmer.latitude is None and farmer.longitude is None

    response = client.post("/auth/register", data=farm_data(email="other@example.com", location_name=""))
    assert response.status_code == 200                   # the form is shown again
    with app.app_context():
        assert User.query.count() == 1


def test_the_location_needs_both_numbers_and_real_values(app, client):
    only_one = client.post("/auth/register", data=farm_data(latitude="-1.03"))
    assert b"both the latitude and the longitude" in only_one.data
    off_the_map = client.post("/auth/register", data=farm_data(latitude="95", longitude="37"))
    assert b"between -90 and 90" in off_the_map.data
    with app.app_context():
        assert User.query.count() == 0

def test_passwords_must_match(app, client):
    response = client.post("/auth/register", data={
        "name": "Jane", "email": "jane@example.com", "location_name": "Kwetu Farm, Thika",
        "password": "password123", "confirm_password": "different123",
    })
    assert b"match" in response.data
    with app.app_context():
        assert User.query.count() == 0


def test_password_must_be_at_least_8_characters(app, client):
    response = register_farmer(client, password="short")
    assert b"Use at least 8 characters." in response.data
    with app.app_context():
        assert Farmer.query.count() == 0


# ---- Login ------------------------------------------------------------

def test_farmer_can_log_in_and_see_dashboard(client):
    register_farmer(client)
    response = login(client, "farmer")

    assert response.headers["Location"] == "/dashboard"
    page = client.get("/dashboard").data
    assert b"Jane Farmer" in page
    assert b"overview of your livestock" in page


def test_wrong_password_and_unknown_email_give_the_same_message(client):
    register_farmer(client)

    wrong_password = login(client, "farmer", password="wrong-password")
    unknown_email = login(client, "farmer", email="nobody@example.com")

    # Identical messages: the form can't be used to discover accounts.
    for response in (wrong_password, unknown_email):
        assert b"Invalid email or password." in response.data


def test_wrong_door_hint_only_after_correct_password(client):
    register_farmer(client)

    # Right password, wrong door: moved to the farmer login, with the hint.
    response = client.post("/auth/login/worker", follow_redirects=True,
                           data={"username": "jane@example.com", "password": "password123"})
    assert response.request.path == "/auth/login/farmer"
    assert b"This is a farmer account" in response.data

    # Wrong password at the wrong door: only the general message.
    response = login(client, "worker", password="wrong-password")
    assert b"Invalid username or password." in response.data
    assert b"This is a farmer account" not in response.data


def test_unknown_role_in_login_address_is_not_found(client):
    assert client.get("/auth/login/admin").status_code == 404


# ---- Pages that need a login ------------------------------------------

def test_dashboard_requires_login(client):
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/?next=")


def test_after_login_user_returns_to_the_page_they_wanted(client):
    register_farmer(client)
    response = client.post("/auth/login/farmer?next=/dashboard",
                           data={"email": "jane@example.com", "password": "password123"})
    assert response.headers["Location"] == "/dashboard"


def test_next_link_to_another_website_is_ignored(client):
    register_farmer(client)
    for evil in ("https://evil.example/", "//evil.example/"):
        response = client.post(f"/auth/login/farmer?next={evil}",
                               data={"email": "jane@example.com", "password": "password123"})
        assert response.headers["Location"] == "/dashboard"
        client.post("/auth/logout")


# ---- Logout -----------------------------------------------------------

def test_logout_only_accepts_post(client):
    register_farmer(client)
    login(client, "farmer")

    # 405 = "method not allowed": a plain link can't log anyone out.
    assert client.get("/auth/logout").status_code == 405

    response = client.post("/auth/logout")
    assert response.headers["Location"] == "/"
    assert client.get("/dashboard").status_code == 302   # logged out now