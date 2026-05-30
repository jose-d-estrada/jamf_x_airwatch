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
import wakepy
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

access_token = None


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
    else:
        print("Token is valid for 20 or more seconds.")
   


# Define functions
def call_jamf_api(method, url, body=None, params=None):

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

    method = getattr(requests, method)

    response = method(**kwargs)

    return response


def get_devices_inventory(token, page, page_count, filter):
    request_url = f"{jamf_server_url}/api/v2/mobile-devices/detail"

    headers = {
        "accept": "application/json",
        'authorization': f'Bearer {token["access_token"]}'
    }

    params = {
        "page": page,
        "page-size": page_count,
        "section": ["GENERAL", "HARDWARE"],
        "sort": ["lastInventoryUpdateDate:desc"],
        "filter": filter
    }

    response = requests.get(
        params=params,
        url=request_url,
        headers=headers
    )

    return response


def check_api_health():
    url = f"{jamf_server_url}/api/v1/health-check"

    response = call_jamf_api(
        method="get",
        url=url
    )

    return response


def get_device_info(device_id):
    url = f"{jamf_server_url}/api/v2/mobile-devices/{device_id}"
    
    response = call_jamf_api(
        method="get",
        url=url
    )

    return response


def get_all_devices_inventory_pages(token, page_count, filter, device_list):
    page = 0
    page_count = 1000
    total_pages = None
    response_devices = []

    while True:
        # Break if total_pages has been sent and current page is greater than or equal to total_pages
        if total_pages and page >= total_pages:
            break

        # Get devices from Jamf for current page
        logger.info(f"Getting devices from Jamf for page {page}...")
        get_devices_inventory_response = get_devices_inventory(
            token=token,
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


while True:
    response = get_device_info(device_id=7930)
    print(response.content)
    time.sleep(10)