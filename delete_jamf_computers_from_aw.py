import requests
import dict2xml
import xmltodict
import sys
import csv
import json
import time
import datetime
import zoneinfo
import re
import os
import math
import logging
import colorama
from urllib.parse import quote, urlencode, quote_plus
from keeper_secrets_manager_core import SecretsManager
from keeper_secrets_manager_core.storage import FileKeyValueStorage

# Get Keeper secrets
os.environ['KSM_CONFIG_SKIP_MODE_WARNING'] = 'TRUE'
jamf_server_url = 'https://aps.jamfcloud.com'
aw_server_url = 'https://airwatch.aps.edu/api'
secrets_manager = SecretsManager(config=FileKeyValueStorage('config.json'))
api_username =  f"aps\\{secrets_manager.get_secret_by_title('Workspace One API Service Account').field('Login', single=True)}"
api_pw =  secrets_manager.get_secret_by_title('Workspace One API Service Account').field('Password', single=True)
api_tenant_id =  secrets_manager.get_secret_by_title('Workspace One API Tenant ID').field('API Key', single=True)


# Define functions
def get_access_token():
    endpoint_url = '/api/oauth/token'
    request_url = f"{jamf_server_url}{endpoint_url}"

    client_id = secrets_manager.get_secret_by_title('Reader Client').field('Client ID', single=True)
    client_secret = secrets_manager.get_secret_by_title('Reader Client').field('Client Secret', single=True)

    body = {
        'client_id': client_id,
        'client_secret': client_secret,
        'grant_type': 'client_credentials'
    }

    result = requests.post(url=request_url, data=body)
    result_json = result.json()
    access_token = {
        "access_token": result_json["access_token"],
        "expires": time.time() + result_json["expires_in"] - 1
    }
    # return access_token
    return access_token


def check_token_expiration(token):
    if "expires_in" in token:
        # print("Found expires_in key.")
        token_expiration_epoch = time.time() + token["expires_in"] - 1
    elif "expires" in token:
        if isinstance(token["expires"], float):
            token_expiration_epoch = token["expires"]
        else:
            # print("Key is in datetime format.")
            token_expiration_dt = datetime.datetime.strptime(token["expires"], "%Y-%m-%dT%H:%M:%S.%fZ")
            token_expiration_dt = token_expiration_dt.replace(tzinfo=datetime.timezone.utc)
            token_expiration_epoch = token_expiration_dt.timestamp() - 1
    
    if token_expiration_epoch < time.time():
        print("Token is already expired. Requesting new token...")
        token = get_access_token()
        return token
    
    if token_expiration_epoch -time.time() <= 20:
        print("Token will expire in 20 seconds. Sending request to keep token alive...")
        token = get_access_token()
        return token

    return token
   

def get_mobile_device_group_by_id(group_id, token):
    request_url = f"{jamf_server_url}/JSSResource/mobiledevicegroups/id/{group_id}"

    headers = {
        "accept": "application/json",
        'authorization': f'Bearer {token["access_token"]}'
    }

    response = requests.get(
        url=request_url,
        headers=headers
    )

    return response


def get_computers_inventory(token, page, page_count):
    request_url = f"{jamf_server_url}/api/v3/computers-inventory"

    headers = {
        "accept": "application/json",
        'authorization': f'Bearer {token["access_token"]}'
    }

    params = {
        "page": page,
        "page-size": page_count,
        "section": ["GENERAL", "HARDWARE"],
        "sort": ["id:desc"]
    }

    response = requests.get(
        params=params,
        url=request_url,
        headers=headers
    )

    return response


def get_aw_devices_in_og(og_id, page, page_size):
    url = f"{aw_server_url}/mdm/devices/search"

    params = {
        "platform": "appleosx",
        "lgid": og_id,
        "orderby": "deviceid",
        "sortorder": "DESC",
        "pagesize": page_size,
        "page": page
    }

    headers = {
        "aw-tenant-code": api_tenant_id,
        "accept": "application/json;version=2"
    }

    response = requests.get(
        url=url,
        auth=requests.auth.HTTPBasicAuth(api_username, api_pw),
        headers=headers,
        params=params
    )

    return response


def aw_delete_device_by_id(device_id):
    request_url = f"{aw_server_url}/mdm/devices/{device_id}"

    headers = {
        "aw-tenant-code": api_tenant_id,
        "Accept": "application/json;version=1"
    }

    response = requests.delete(
        url=request_url,
        auth=requests.auth.HTTPBasicAuth(api_username, api_pw),
        headers=headers
    )

    return response


def create_directory(parent_dir, dir):
    dir_path = os.path.join(parent_dir, dir)
    if not os.path.isdir(dir_path):
        print(f"Creating directory {dir_path}...")
        os.mkdir(dir_path)
    else:
        print(f"Directory {dir_path} already exists.")
    return dir_path


def ask_for_confirmation(prompt):
    while True:
        response = input(f"{prompt} (y/n): ").lower()
        if response in ["y", "yes"]:
            return True
        elif response in ["n", "no"]:
            return False
        else:
            print("Please enter y or n.")


# Start main script

# Get current working directory and set logs directory
cwd = os.getcwd()
logs_dir = create_directory(parent_dir=cwd, dir="computers_logs")

# Get current date time and format it
now = datetime.datetime.now()
format_string = "%m-%d-%Y_%H-%M-%S-%f"
formatted_now = now.strftime(format_string)

# Create logger object and set level
logger = logging.getLogger('logger')
logger.setLevel(logging.DEBUG)

# Set log message format
formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

# Create a file handler to write logs to a file
log_file_name = f"delete_jamf_devices_from_aw_{formatted_now}.log"
log_file = os.path.join(logs_dir, log_file_name)
file_handler = logging.FileHandler(log_file)
file_handler.setLevel(logging.DEBUG)
file_handler.setFormatter(formatter)

# Create a stream handler to print logs to the console
console_handler = logging.StreamHandler()
console_handler.setLevel(logging.DEBUG)  # You can set the desired log level for console output
console_handler.setFormatter(formatter)

# Add the handlers to the logger
logger.addHandler(file_handler)
logger.addHandler(console_handler)

# Get Jamf API token
logger.info("Getting Jamf API token...")
token = get_access_token()

# Get all computers from Jamf
jamf_computers = []
page = 0
page_count = 1000
total_pages = None

while True:
    # Break if total_pages has been sent and current page is greater than or equal to total_pages
    if total_pages and page >= total_pages:
        break

    # Get computers from Jamf for current page
    logger.info(f"Getting computers from Jamf for page {page}...")
    get_computers_inventory_response = get_computers_inventory(
        token=token,
        page=page,
        page_count = page_count
    )

    logger.info(f"Response code: {get_computers_inventory_response.status_code}")

    # Convert response to json and get computers array (results)
    computers_inventory = get_computers_inventory_response.json()
    computers = computers_inventory["results"]
    
    # If page is 0, get total_computers from response and calculate total pages
    if page == 0:
        total_computers = computers_inventory["totalCount"]
        total_pages = math.ceil(int(total_computers) / int(page_count))
    
    # Add computers array from current page to jamf_computers
    jamf_computers.extend(computers)

    page = page + 1

logger.info(f"total computers api: {total_computers}")
logger.info(f"total computers array: {len(jamf_computers)}")

# Get all computers from AW
aw_computers = {}
page = 0
page_size = 500
total_pages = None

while True:
    if total_pages and page >= total_pages:
            break
    
    logger.info(f"Getting computers from AW for page {page}...")
    get_aw_devices_in_og_response = get_aw_devices_in_og(
        og_id=570,
        page=page,
        page_size=page_size
    )

    logger.info(f"Response code: {get_aw_devices_in_og_response.status_code}")

    aw_devices = get_aw_devices_in_og_response.json()
    computers = aw_devices["Devices"]
    
    if page == 0:
        total_computers = aw_devices["Total"]
        total_pages = math.ceil(int(total_computers) / int(page_size))

    for computer in computers:
        serial_number = computer["SerialNumber"]
        if serial_number in aw_computers:
            aw_computers[serial_number].append(computer)
        else:
            aw_computers[serial_number] = [computer]

    page = page + 1

logger.info(f"total computers api: {total_computers}")
logger.info(f"total computers array: {len(aw_computers.values())}")

# Loop through Jamf computers and find computers to delete from AW
computers_to_delete = []

for computer in jamf_computers:
    id = computer["id"]
    serial_number = computer["hardware"]["serialNumber"]
    last_enrollment = computer["general"]["lastEnrolledDate"]
    logger.info("\n")
    logger.info(f"Working on computer {serial_number}...")

    # Continue to next computer is last enrollment datetime does not exist (computer most likely didn't finish enrollment in Jamf)
    if not last_enrollment:
        logger.info("Computer does not have a last enrollment datetime. Skipping.")
        continue

    # Continue to next computer if current computer was not found in AW
    if serial_number not in aw_computers:
        logger.info("Computer was not found in AW. Skipping.")
        continue

    # Get AW computer details and last enrollment datetime
    aw_computer_list = aw_computers[serial_number]

    for aw_computer in aw_computer_list:
        aw_id = aw_computer["Id"]["Value"]
        aw_last_enrollment = aw_computer["LastEnrolledOn"]

        # Create computer_details dict
        computer_details = {
            "serial_number": serial_number,
            "jamf_enrollment": last_enrollment,
            "aw_enrollment": aw_last_enrollment,
            "jamf_id": id,
            "aw_id": aw_id
        }

        # If AW last enrollment does not exist, append device to computers to delete array and continue. No need to compare datetimes.
        if not aw_last_enrollment:
            logger.info(f"Computer {serial_number}, ID {aw_id} does not have a last enrollment datetime in AW. Adding to computers_to_delete array.")
            computers_to_delete.append(computer_details)
            continue

        # Convert datetime strings to python datetime objects for comparison
        le_object = datetime.datetime.fromisoformat(last_enrollment)
        le_object_utc = le_object.replace(tzinfo=zoneinfo.ZoneInfo("UTC"))
        le_object_aware = le_object_utc.astimezone(zoneinfo.ZoneInfo("America/Denver"))

        aw_le_object = datetime.datetime.fromisoformat(aw_last_enrollment)
        aw_le_object_aware = aw_le_object.astimezone(zoneinfo.ZoneInfo("America/Denver"))

        # If Jamf last enrollment datetime is greater than AW, add computer to computers_to_delete array
        if le_object_aware > aw_le_object_aware:
            logger.info(f"Computer {serial_number} was enrolled in Jamf on {le_object_aware}. This is greater than the AW enrollment datetime of {aw_le_object_aware} for AW ID {aw_id}. Adding to computers_to_delete_array.")
            computers_to_delete.append(computer_details)
        else:
            logger.info(f"Computer {serial_number} was enrolled in Jamf on {le_object_aware}. This is LESS than the AW enrollment datetime of {aw_le_object_aware} for AW ID {aw_id}.")



# Create CSV file with computers that will be deleted
csv_file_path = os.path.join(logs_dir, f'jamf_devices_removed_from_aw_{formatted_now}.csv')

with open(csv_file_path, 'w') as csv_file:
    fieldnames = [
        "serial_number",
        "jamf_enrollment",
        "aw_enrollment",
        "jamf_id",
        "aw_id"
    ]
    
    writer = csv.DictWriter(csv_file, fieldnames=fieldnames, extrasaction='ignore')
    writer.writeheader()
    writer.writerows(computers_to_delete)

if len(computers_to_delete) == 0:
    logger.info("No computers to delete from AW were found. Exiting.")
    sys.exit(0)

logger.info(f"Computers to delete: {len(computers_to_delete)}")

logger.info("\n")
logger.info("Asking for user confirmation before deleting computers...")
colorama.init(autoreset=False)
print(colorama.Fore.RED + colorama.Style.BRIGHT)

# Ask for user confirmation before proceeding
print(f"WARNING: {len(computers_to_delete)} computers will be deleted from AW.")
confirmation = ask_for_confirmation(
    prompt="Do you want to proceed?"
)

print(colorama.Style.RESET_ALL)
if not confirmation:
    logger.warning("User chose not to proceed with deleting computers from AW. Exiting.")
    sys.exit(0)

logger.info("User chose to proceed with deleting computers from AW.")

# Delete computers from AW
for computer in computers_to_delete:
    logger.info("\n")
    serial_number = computer["serial_number"]
    aw_id = computer["aw_id"]
    logger.info(f"Deleting computer {serial_number}, ID {aw_id} from Airwatch...")

    delete_device_response = aw_delete_device_by_id(device_id=aw_id)
    delete_device_response_code = delete_device_response.status_code
    logger.info(f"Response code: {delete_device_response_code}")
    if delete_device_response_code != 200:
        logger.error(f"Error deleting device: {delete_device_response.content}")
        sys.exit(1)
