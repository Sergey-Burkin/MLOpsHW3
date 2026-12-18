import json
import os
from pathlib import Path
from secrets import token_hex

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / 'data/service_state.json'
STATE = json.loads(STATE_PATH.read_text())
USERS = {row['user_id']: row for row in STATE['identities']}
load_dotenv(ROOT / '.env')


def tokens():
    return {user: os.getenv(f'NIMBUSDESK_TOKEN_{user.upper()}') for user in USERS}


if __name__ == '__main__':
    path = ROOT / '.env'
    if not path.exists():
        with path.open('x') as out:
            path.chmod(0o600)
            for name in ['DB_PASSWORD', *(f'NIMBUSDESK_TOKEN_{user.upper()}' for user in USERS)]:
                print(f'{name}={token_hex(24)}', file=out)
