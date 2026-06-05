import requests
import sys
import csv
import json
import time
import datetime
import zoneinfo
import os
import math
import logging
import wakepy
from keeper_secrets_manager_core import SecretsManager
from keeper_secrets_manager_core.storage import FileKeyValueStorage

# Get Keeper secrets
os.environ['KSM_CONFIG_SKIP_MODE_WARNING'] = 'TRUE'
jamf_server_url = 'https://aps.jamfcloud.com'
aw_server_url = 'https://airwatch.aps.edu/api'
secrets_manager = SecretsManager(config=FileKeyValueStorage('config.json'))

access_token = None

# Define functions
def get_access_token():
    endpoint_url = '/api/oauth/token'
    request_url = f"{jamf_server_url}{endpoint_url}"

    client_id = secrets_manager.get_secret_by_title('App Assignment Automation API Client').field('Client ID', single=True)
    client_secret = secrets_manager.get_secret_by_title('App Assignment Automation API Client').field('Client Secret', single=True)

    body = {
        'client_id': client_id,
        'client_secret': client_secret,
        'grant_type': 'client_credentials'
    }

    result = requests.post(url=request_url, data=body)

    if result.status_code != 200:
        print(f"Error getting token (code {result.status_code}): {result.content}")
        sys.exit(1)

    print("Successfully obtained access token.")
    result_json = result.json()

    global access_token

    access_token = {
        "access_token": result_json["access_token"],
        "expires": time.time() + result_json["expires_in"] - 1
    }


def check_token_expiration():
    if not access_token:
        get_access_token()

    if "expires_in" in access_token:
        # print("Found expires_in key.")
        token_expiration_epoch = time.time() + access_token["expires_in"] - 1
    elif "expires" in access_token:
        if isinstance(access_token["expires"], float):
            token_expiration_epoch = access_token["expires"]
        else:
            # print("Key is in datetime format.")
            token_expiration_dt = datetime.datetime.strptime(access_token["expires"], "%Y-%m-%dT%H:%M:%S.%fZ")
            token_expiration_dt = token_expiration_dt.replace(tzinfo=datetime.timezone.utc)
            token_expiration_epoch = token_expiration_dt.timestamp() - 1
    
    if token_expiration_epoch < time.time():
        print("Token is already expired. Requesting new token...")
        get_access_token()
    elif token_expiration_epoch - time.time() <= 20:
        print("Token will expire in 20 seconds. Fetching new token...")
        get_access_token()

   
def call_jamf_api(method, url, body=None, params=None, json=None):

    check_token_expiration()
    
    headers = {
        "accept": "application/json",
        'authorization': f'Bearer {access_token["access_token"]}'
    }

    kwargs = {
        "url": url,
        "headers": headers
    }

    if body:
        kwargs["body"] = body

    if params:
        kwargs["params"] = params

    if json:
        kwargs["json"] = json

    if params:
        kwargs["params"] = params

    method = getattr(requests, method)

    response = method(**kwargs)

    return response


def get_device_info(device_id):
    url = f"{jamf_server_url}/api/v2/mobile-devices/{device_id}"
    
    response = call_jamf_api(
        method="get",
        url=url
    )

    return response
   

def get_devices_inventory(page, page_count, filter):
    url = f"{jamf_server_url}/api/v2/mobile-devices/detail"


    params = {
        "page": page,
        "page-size": page_count,
        "section": ["GENERAL", "HARDWARE"],
        "sort": ["lastInventoryUpdateDate:desc"],
        "filter": filter
    }

    response = call_jamf_api(
        method="get",
        params=params,
        url=url
    )

    return response


def check_api_health(token):
    request_url = f"{jamf_server_url}/api/v1/health-check"

    headers = {
        "accept": "application/json",
        'authorization': f'Bearer {token["access_token"]}'
    }
        
    response = requests.get(
        url=request_url,
        headers=headers
    )

    return response


def get_all_devices_inventory_pages(page_count, filter, device_list):
    page = 0
    page_count = 1000
    total_pages = None

    while True:
        # Break if total_pages has been sent and current page is greater than or equal to total_pages
        if total_pages and page >= total_pages:
            break

        # Get devices from Jamf for current page
        logger.info(f"Getting devices from Jamf for page {page}...")
        get_devices_inventory_response = get_devices_inventory(
            page=page,
            page_count = page_count,
            filter=filter
        )

        logger.info(f"Response code: {get_devices_inventory_response.status_code}")

        if get_devices_inventory_response.status_code != 200:
            logger.error(f"Error getting devices: {get_devices_inventory_response.content}")
            sys.exit(1)

        # Convert response to json and get devices array (results)
        devices_inventory = get_devices_inventory_response.json()
        devices = devices_inventory["results"]
        
        # If page is 0, get total_devices from response and calculate total pages
        if page == 0:
            total_devices = devices_inventory["totalCount"]
            total_pages = math.ceil(int(total_devices) / int(page_count))
        
        # Add devices array from current page to jamf_devices
        device_list.extend(devices)

        page = page + 1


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


def append_to_csv(file_path, data):
    with open(file_path, 'a', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(data)


def send_installed_apps_command(client_data):
    url = f"{jamf_server_url}/api/v2/mdm/commands"

    json = {
        "clientData": client_data,
        "commandData": {
            "commandType": "INSTALLED_APPLICATION_LIST"
        }
    }

    response = call_jamf_api(
        method="post",
        url=url,
        json=json
    )

    return response


def send_rts_command(client_data, wifi_profile_data):
    url = f"{jamf_server_url}/api/v2/mdm/commands"

    json = {
        "clientData": client_data,
        "commandData": {
            "commandType": "ERASE_DEVICE",
            "disallowProximitySetup": True,
            "returnToService": {
                "enabled": True,
                "wifiProfileData": wifi_profile_data
            }
        }
    }

    response = call_jamf_api(
        url=url,
        method="post",
        json=json
    )

    return response


def send_blank_push(client_management_ids):
    url = f"{jamf_server_url}/api/v2/mdm/blank-push"

    json = {
        "clientManagementIds": client_management_ids
    }

    response = call_jamf_api(
        method="post",
        url=url,
        json=json
    )

    return response


def send_email(
        api_key,
        to, 
        subject,
        body,
        sender = "TechApps NoReply <techapps-noreply@aps.edu>"
    ):

    url = "https://api.mailgun.net/v3/mg.aps.edu/messages"

    headers = {
        "Accept": "application/json"
    }

    data = {
        "from": sender,
        "to": to,
        "subject": subject,
        "html": body
    }

    response = requests.post(
        url=url,
        headers=headers,
        data=data,
        auth=("api", api_key)    
    )

    return response


def send_error_email(error):
    api_key = secrets_manager.get_secret_by_title('mg.aps.edu Domain Sending Key').field('API Key', single=True)

    subject = "Student iPad Wipe Errored Out"

    body = f"""
    <!DOCTYPE html>
    <html>
        <head>
        </head>
        <body">

            <p>The student iPad wipe errored out. The error is below.</p>

            <p>{error}</p>
        </body>
    </html>
    """

    response = send_email(
        api_key=api_key,
        to="jose.estrada@aps.edu",
        subject=subject,
        body=body
    )

    return response


def force_ddm_sync(clientManagementId):
    url=f"{jamf_server_url}/api/v1/ddm/{clientManagementId}/sync"

    response = call_jamf_api(
        method="post",
        url=url
    )

    return response


# Start main script

# Get current working directory and set logs directory
cwd = os.getcwd()
output_dir = create_directory(parent_dir=cwd, dir="student_ipads_2026")
logs_dir = create_directory(parent_dir=output_dir, dir="wipe_jamf_student_ipads_logs")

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
log_file_name = f"student_device_wipe_{formatted_now}.log"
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

# Import return to service command text from file
logger.info("Importing wifi profile data...")
with open("wifi_profile_data.txt", "r") as file:
    wifi_profile_data = file.read()
logger.info(f"Wifi profile data: {wifi_profile_data}")


# Device filters
rts_filter = '(department=="121Student iPads",department=="Specialty Spaces iPads");(osVersion=="17.*",osVersion=="18.*",osVersion=="26.*");managed==true'
non_rts_filter = '(department=="121Student iPads",department=="Specialty Spaces iPads");(osVersion!="17.*";osVersion!="18.*";osVersion!="26.*");managed==true'
student_ipad_filter = '(department=="121Student iPads",department=="Specialty Spaces iPads");managed==true'
page_count = 1000

# List of RTS compatible student devices
student_devices = []

# Get all RTS compatible student devices and add them to student_devices list
get_all_devices_inventory_pages(
    page_count=page_count,
    filter=rts_filter,
    device_list=student_devices
)

# Import CSV of devices wipe command has already been sent to
logger.info("\n")
wipe_sent = {}
enrollment_greater_than_cutoff = []
wipe_eligible_devices = []
csv_file = os.path.join(output_dir, f"student_ipads_2026_wipe_sent.csv")
if os.path.exists(csv_file):
    logger.info(f"Wipe sent CSV file was found at path {csv_file}.")
    logger.info("Creating dict from CSV file...")
    with open(csv_file, 'r') as file:
        reader = csv.DictReader(file)
        for row in reader:
            key = row["serialNumber"]
            wipe_sent[key] = row
else:
    # Create csv file if it doesn't exist
    logger.info(f"Wipe sent CSV file does not exist. Creating file...")
    append_to_csv(
        file_path=csv_file,
        data=["serialNumber", "deviceId", "managementId", "osVersion", "lastInventoryUpdate", "dateTimeWipeSent", "wipeCommandUuid"]
    )

# Cuttoff last enrollment date to exclude from device wipe
le_cutoff = "2026-05-30T00:00:00Z"
le_cutoff_aware = datetime.datetime.fromisoformat(le_cutoff)

# Loop through student devices and check if they've already been sent wipe or were enrolled after cutoff date
logger.info("\n")
for device in student_devices:
    serial_number = device["hardware"]["serialNumber"]

    # Get last enrolled date
    last_enrolled_date = device["general"]["lastEnrolledDate"]
    le_object = datetime.datetime.fromisoformat(last_enrolled_date)
    le_object_utc = le_object.replace(tzinfo=zoneinfo.ZoneInfo("UTC"))
    le_object_aware = le_object_utc.astimezone(zoneinfo.ZoneInfo("America/Denver"))

    # Exclude device from wipe if it is found in csv
    if serial_number in wipe_sent:
        date_wipe_sent = wipe_sent[serial_number]["dateTimeWipeSent"]
        logger.info(f"Device {serial_number} was sent wipe on {date_wipe_sent}. Will not send wipe command.")
        continue
    
    # Exclude device from wipe if it was enrolled after cutoff date
    if le_object_aware > le_cutoff_aware:
        logger.info(f"Device {serial_number} was enrolled on {last_enrolled_date}, which is greater than the cutoff. Will not send wipe command.")
        enrollment_greater_than_cutoff.append(device)
        continue

    logger.info(f"Device {serial_number} is enrolled and has not already been sent wipe command.")
    wipe_eligible_devices.append(device)

# Log device counts
logger.info("\n")
logger.info(f"Total devices: {len(student_devices)}")
logger.info(f"Wipe already sent devices: {len(wipe_sent.keys())}")
logger.info(f"Last enrolled date greater than cutoff devices: {len(enrollment_greater_than_cutoff)}")
logger.info(f"Wipe eligible devices: {len(wipe_eligible_devices)}")

wipe_eligible_device_count = len(wipe_eligible_devices)

# Exit if there are no wipe eligible devices
if wipe_eligible_device_count  == 0:
    logger.info("There are no Wipe eligible devices. Exiting.")
    sys.exit(0)

# Define chunk size and rest time for wipe
chunk_size = 4000
rest_time = 1800

# Ask for user confirmation before proceeding
print(f"WARNING: Wipe command will be sent to {wipe_eligible_device_count } devices. Chunk size: {chunk_size}, rest time: {rest_time}.")
confirmation = ask_for_confirmation(
    prompt="Do you want to proceed?"
)

# Exit if user did not confirm
if not confirmation:
    logger.warning("User chose not to proceed with sending Wipe command. Exiting.")
    sys.exit(0)

# Proceed with wipe if user entered y
logger.info("User chose to proceed with sending Wipe command.")
with wakepy.keep.presenting():
    logger.info("\n")
    for i in range(0, wipe_eligible_device_count , chunk_size):
        # Get devices in this chunk
        range_max = (i + chunk_size)
        if range_max > wipe_eligible_device_count:
            range_max = wipe_eligible_device_count 
        logger.info(f"Working on devices {i + 1} - {range_max}")
        chunk = wipe_eligible_devices[i:(range_max)]
        logger.info(f"{len(chunk)} devices in this chunk.")

        # Loop through each device and send wipe
        for device in chunk:
            serial_number = device["hardware"]["serialNumber"]
            device_id = device["mobileDeviceId"]
            management_id = device["general"]["managementId"]
            os_version = device["general"]["osVersion"]
            last_inventory_update = device["general"]["lastInventoryUpdateDate"]

            client_data = [
                {
                    "managementId": management_id
                }
            ]

            # Send wipe to device
            logger.info(f"Sending command to device {serial_number}, {management_id}. Last inventory update {last_inventory_update}...")
            wipe_command_response = send_rts_command(
                client_data=client_data,
                wifi_profile_data=wifi_profile_data
            )

            # Exit script and send error email if wipe command did not go through
            if wipe_command_response.status_code != 201:
                logger.error(f"Error {wipe_command_response.status_code} sending wipe command. Error: {wipe_command_response.content}")
                
                logger.info("Sending error email...")
                email_response = send_error_email(
                    error=wipe_command_response.content
                )
                logger.info(f"Email response: {email_response.content}")
                sys.exit(1)

            # Get wipe command uuid
            wipe_command_results = wipe_command_response.json()
            wipe_command_uuid = wipe_command_results[0]["id"]
            
            # Send blank push to device to speed up wipe
            logger.info(f"Sending blank push to device {serial_number}, {management_id}.")
            blank_push_command_response = force_ddm_sync(
                clientManagementId=management_id
            )
            logger.info(f"Blank push reponse: {blank_push_command_response.status_code}")

            # Append device details to csv
            append_to_csv(
                file_path=csv_file,
                data=[
                    serial_number,
                    device_id,
                    management_id,
                    os_version,
                    last_inventory_update,
                    (datetime.datetime.now()).strftime("%Y-%m-%d %H:%M:%S"),
                    # "test"
                    wipe_command_uuid
                ]
            )

        # Sleep for rest_time seconds, or exit if no more chunks left
        if range_max < wipe_eligible_device_count :
            logger.info(f"Sleeping {rest_time} seconds before moving on to next chunk...")
            time.sleep(rest_time)
        logger.info("\n")