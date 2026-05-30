from requests_oauthlib import OAuth2Session
import os
from keeper_secrets_manager_core import SecretsManager
from keeper_secrets_manager_core.storage import FileKeyValueStorage

# Get Keeper secrets
os.environ['KSM_CONFIG_SKIP_MODE_WARNING'] = 'TRUE'
jamf_server_url = 'https://aps.jamfcloud.com'
secrets_manager = SecretsManager(config=FileKeyValueStorage('config.json'))

# 1. Define your client credentials and endpoints
client_id = secrets_manager.get_secret_by_title('Reader Client').field('Client ID', single=True)
client_secret = secrets_manager.get_secret_by_title('Reader Client').field('Client Secret', single=True)
refresh_url = f"{jamf_server_url}/api/v1/oauth/token"

# 2. Your existing token dictionary
# Note: 'expires_in' (seconds remaining) or 'expires_at' (Unix timestamp) 
# must be included so requests-oauthlib knows when it's expired.
token = oauth

# 3. Define a callback to save new tokens
def token_updater(new_token):
    """
    This function triggers automatically whenever a token is refreshed.
    Use it to save the new tokens to your database, config file, or env.
    """
    print("Token was automatically refreshed!")
    # Example: database.save_tokens(new_token)
    # new_token is a dict containing the new access_token, refresh_token, etc.


# 4. Initialize the automated session
# 'auto_refresh_url' and 'token_updater' are the magic keys here.
session = OAuth2Session(
    client_id=client_id,
    token=token,
    auto_refresh_url=refresh_url,
    auto_refresh_kwargs={"client_id": client_id, "client_secret": client_secret},
    token_updater=token_updater
)

# 5. Make API calls normally
# You never have to manually check expiration again.
user_profile = session.get("https://api.example.com/v1/me").json()
user_orders = session.get("https://api.example.com/v1/orders").json()