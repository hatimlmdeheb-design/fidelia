"""Management commands: python -m app.cli seed | create-superadmin EMAIL NAME"""

import getpass
import sys

from app.core.db import SessionLocal, set_rls
from app.core.security import hash_password, password_problems
from app.services.seed import ensure_superadmin, seed_reference_data


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("seed", "create-superadmin"):
        print(__doc__)
        return 1
    with SessionLocal() as db:
        set_rls(db, bypass=True)
        seed_reference_data(db)
        if argv[0] == "create-superadmin":
            if len(argv) < 3:
                print("uso: create-superadmin EMAIL 'Nombre'")
                return 1
            pw = getpass.getpass("Contraseña: ")
            if problems := password_problems(pw):
                print("Contraseña débil: " + "; ".join(problems))
                return 1
            ensure_superadmin(db, argv[1], argv[2], hash_password(pw))
        db.commit()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
