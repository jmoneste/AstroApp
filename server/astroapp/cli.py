import getpass
from .database import migrate
from .security import initialize_admin


def main():
    migrate()
    while True:
        password = getpass.getpass("Set administrator password (12+ characters): ")
        if len(password) < 12:
            print("Password must contain at least 12 characters. Please try again.")
            continue
        if password != getpass.getpass("Confirm password: "):
            print("Passwords do not match. Please try again.")
            continue
        initialize_admin(password)
        break
    print("Administrator configured")

if __name__ == "__main__":
    main()
