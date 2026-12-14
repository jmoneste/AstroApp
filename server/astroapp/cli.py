import getpass
from .database import migrate
from .security import initialize_admin


def main():
    migrate()
    password = getpass.getpass("Set administrator password (12+ characters): ")
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords do not match")
    initialize_admin(password)
    print("Administrator configured")

if __name__ == "__main__":
    main()
