# ---------------------------
# IMPORT LIBRARIES
# ---------------------------
import os 
import sys
import csv
import simplejson as json
from datetime import time, datetime
from tqdm import tqdm
import pandas as pd
import re
import logging
from pathlib import Path
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
#WORK_REPO = Path(r"C:\\Users\\swart053\\Documents\\VSC\\saa-nexus-scripts") # Adjust base path based on location
#HOME_REPO = Path(r"C:\\Users\\swart053\\Documents\\VSC\\test") # Adjust base path based on location
HOME_REPO = Path("/mnt/files/Work/SAA/python")
WORK_REPO = Path("/mnt/files/Work/SAA/python/saa-nexus-scripts")
sys.path.append(str(WORK_REPO))
from modules import memorix
from modules import saa
from modules import wrapper
PREFIX = 'stadsarchief'


'''
   Script for analyzing group and category codes in memorix and assign a type,
   being either a category or a collection_description.
   This script uses regex patterns to split all codes into equals.
   Based on that output a choise is made to assign a type. 
   All data is output to a csv.
   
   The following data is needed; 
   * CSV file of all records that have a groupscode 

   Scripts used are: 
   * 

   Usage:
   python unlink_all_assets.py --env [prod/acc]
   
   Modules used are:
   * api.get_record(uuid)
   * api.update_record(uuid, turtle)

   This script does in order:  
   1) Setup logging and create directories if needed
   2) CONFIRM ENVIRONMENT AND ASK TO PROCEED
   3) Create dataframes from record uuid's
   4) Setup threadpool workload division
   5) Retrieve record from Memorix with a single uuid per iteration divided over max workload number 
   6) Read record and find asset with filename
   7) Write CSV outputs

   Output files are: 
   * logs/location_migration{current_date}.log
   * files/errors_{env}.csv
   * files/assets_{env}.csv

'''

# ---------------------------
# CLI ARGS
# ---------------------------
env = sys.argv[1]  # "acc" or "prod"

# -----------------------------------
# DECLARATIONS
# -----------------------------------
current_datetime = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
project_name = 'category_or_collection_description'             

data = Path(HOME_REPO,'data',project_name, 'source', f'groups_.csv')              

# -----------------------------------
# NAMESPACES
# -----------------------------------
API_PREFIXES = {'acc': 'https://ams-migrate.memorix.io', 'prod': 'https://stadsarchiefamsterdam.memorix.io'}

# -----------------------------------
# FILE MANAGEMENT
# -----------------------------------
def check_file_exist(project_name, file, log, file_type='csv'):

    sys.path.append(str(HOME_REPO))

    TYPE = {'csv' : '.csv', 'log' :  f'_{str(current_datetime)}.log'}
    FOLDER = {'csv' : 'export', 'log' : 'log'}
    
    filename = Path(HOME_REPO,'data',project_name, FOLDER[file_type],f'{file}{TYPE[file_type]}')
    
    os.makedirs(Path(filename.parent), exist_ok=True)
    
    if os.path.exists(filename):
        os.makedirs(Path(HOME_REPO,'data',project_name, FOLDER[file_type], 'OLD/'), exist_ok=True)
        old_file = Path(HOME_REPO,'data',project_name, FOLDER[file_type], 'OLD/', f'{file}_{current_datetime}{TYPE[file_type]}')
        os.rename(filename, old_file)
        log.info(f'Filename {filename} already existed. Archived file with current date timestamp and moved to dir: OLD')
             
    return filename


def setup_logging(env, name, project_name, type='csv'):
    
    log = logging.getLogger('organizer')
    log.setLevel(logging.DEBUG)

    file = check_file_exist(project_name, f'{name}_{env}', log, type)

    if type == 'log':
        log_file = file
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        ch = logging.StreamHandler(sys.stdout)
        ch.setLevel(logging.INFO)
        ch.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        log.addHandler(fh)
        log.addHandler(ch)
        return log
    else:
        return file


def create_csv(my_data, file):

    if type(my_data) == list and len(my_data) >= 0:
        my_df = pd.DataFrame(my_data)  
    else:
        my_df = my_data  

    my_df.to_csv(
        file,
        mode="w",
        sep=';',
        index=False
    )

    return file

# -----------------------------------
# ENVIRONMENT SETUP
# -----------------------------------
def get_settings_file(env):
    if env == "acc":
        return "settings.temp.json"
    if env == "prod":
        return "settings.prod.json"
    raise ValueError("env must be 'acc' or 'prod'")


def get_api(env):
    if env == 'acc':
        PREFIX = API_PREFIXES[env]
        settings_file = Path(WORK_REPO, 'settings.json') 
    elif env == 'prod':
        PREFIX = API_PREFIXES[env]
        settings_file = Path(WORK_REPO, 'settings.prod.json') 
    else:
        raise ValueError("Environment must be 'acc' or 'prod'")

    settings = saa.readJsonFile(settings_file) 

    return memorix.ApiClient(settings)


def get_helper(env):
    api = get_api(env)
    helper = wrapper.ApiBuildingBlocks(api)
    return api, helper

def get_with_retry(api, uuid, log, attempts=4):
    for attempt in range(attempts):
        response = api.get_assets_for_record(uuid)
        if response.status_code == 200:
            return response
        if response.status_code == 404:      
            return response
        wait = 2 ** attempt                  
        log.warning(f'{uuid}: status {response.status_code}, retry in {wait}s')
        time.sleep(wait)
    return response

# -----------------------------------
# PATTERNS
# -----------------------------------
groepen = pd.read_csv(
    data, sep=';', index_col=0,
    low_memory=False,
    dtype='string',                # every column comes in as pandas type string where NaN stays a string
    keep_default_na=False,    # "" stays "" instead of becoming NaN/float coercion attempts
)

print(groepen)
vb_pattern = r"^(vb.*|\d+\s?[a-zA-Z]?\s?(,|-|en)\s?\d+\s?[a-zA-Z]?(\s?(,|-|en)\s?\d+\s?[a-zA-Z]?)*)$"
# VBs zijn groepscodes met woord 'vb', of de combinatie van [nummer] [optionele letter] [komma / streepje / 'en'] [nummer] [optionele letter] en dat herhalend, dus bijvoorbeeld '112A - 113D, 115 en 118D'
vb = groepen[groepen['Series.rico:identifier'].str.contains(vb_pattern, case=False, na=False)]
vb[vb['Series.rico:title'].str.contains('geen beschrijving', na=False)]
# Rubrieken zijn groepscodes 
# 1) beginnend met [streepje] [cijfer] dus bijvoorbeeld '-1.712 / 2'
# 2) [nummer] [punt] [nummer] en dat herhalend dus '2.15.3'
# 3) beginnend met [optionel 1 cijfer] [punt] [2 cijfers] dus '.07.515'
rubriek = groepen[groepen['Series.rico:identifier'].str.contains(r"^(-\d.*|\d+\.(\d+\.)*\d+\.?|\d?\.\d+\d+.+)$", case=False, na=False)]
# Alle losse streepjes
streepje = groepen[groepen['Series.rico:identifier'].str.contains(r"^(\s*-\s*)$", case=False, na=False)].sort_values('Series.rico:title')#.to_csv('los_streepje.csv')
leeg = groepen[groepen['Series.rico:identifier'].isna()]
# Lege groepscodes die een datering of uiterlijke vorm hebben
leeg[(~leeg['Series.rico:physicalOrLogicalExtent'].isna() | ~leeg['Series.rico:isAssociatedWithDate.rico:hasEndDate'].isna() | ~leeg['Series.rico:isAssociatedWithDate.rico:hasBeginningDate'].isna() | ~leeg['Series.rico:isAssociatedWithDate.rico:expressedDate'].isna())]
# Lege groepscodes die GEEN datering of uiterlijke vorm hebben
leeg[(leeg['Series.rico:physicalOrLogicalExtent'].isna() & leeg['Series.rico:isAssociatedWithDate.rico:hasEndDate'].isna() & leeg['Series.rico:isAssociatedWithDate.rico:hasBeginningDate'].isna() & leeg['Series.rico:isAssociatedWithDate.rico:expressedDate'].isna())]
# Dit is wat bovenstaande nog niet heeft gematcht
subset = groepen[~groepen['Series.rico:identifier'].str.contains(r"^(-\d.*|\s*-\s*|vb.*|\d+\.(\d+\.)*\d+\.?|\d+[a-zA-Z]? ?- ?\d+[a-zA-Z]?|-\d\.\d+.+|\d?\.\d+\d+.+|\d+ ?, ?\d+|\d+\s?[a-zA-Z]?\s?(,|-|en)\s?\d+\s?[a-zA-Z]?(\s?(,|-|en)\s?\d+\s?[a-zA-Z]?)*)$", case=False, na=True)] #.to_csv('not_matched.csv')
print(subset)
# 1 los getal
subset[subset['Series.rico:identifier'].str.contains(r"^\d$")].sort_values('Series.rico:identifier').to_csv('1_los_getal.csv')
# Twee of meer losse digits (boven 99 bewerking/vermissing code?)
subset[subset['Series.rico:identifier'].str.contains(r"^\d\d+$")].sort_values('Series.rico:identifier').to_csv('2_of_meer_losse_getallen.csv')
# Al het resterende met een punt
subset[subset['Series.rico:identifier'].str.contains(r"\.")].sort_values('Series.rico:identifier').to_csv('resterende_met_punt.csv')
# Al het resterende met een streepje
subset[subset['Series.rico:identifier'].str.contains("-")].sort_values('Series.rico:identifier').to_csv('resterende_met_streepje.csv')
# Romeins cijfer, losse letter, code ZWA, code Eil
subset[~subset['Series.rico:identifier'].str.contains(r"\.|^\d+$|-")].sort_values('Series.rico:identifier').to_csv('laatste_restje.csv')

vb.to_csv('all_VBs.csv')
# -----------------------------------
# FUNCTIONS
# -----------------------------------
'''def handle_bad(line):
    print("SKIPPED:", line)
    return None  # returning None skips the row

df = pd.read_csv("data.csv", sep=";", index_col=0, on_bad_lines=handle_bad)'''

def merge_dataframes(df, rights_df):

    merged = df.merge(rights_df[['uuid', 'Digitaliseren', 
            'Openbaarheidsbeperking', 'Opmerkingen', 'Downloaden', 
            'Reserveren', 'Fysiek aanwezig']], on = 'uuid', how='left')
    
    return merged


def add_server_status(df, failed):
    df = df.copy()
    df['server_status'] = ''
    df.loc[df['uuid'].isin(failed), 'server_status'] = 'uuid not on server'
    return df

    
def main():


    log = setup_logging(env, 'log', project_name, 'log')
    log = setup_logging(env, 'log', project_name, 'log')

    log.info(f'ENVIRONMENT: {env}') 
    input('\t\"COLLECT AND ALTER DATA NOW?\": (Y/N)')    
    asset_df = pd.read_csv(record_uuids, dtype={'uuid': str})
    api, helper = get_helper(env) 
  

                       
    '''for record in g.subjects(RDF.type, MEMORIX.Record):
    
            #identifier = df['identifier'].iloc[0]
            #row = df.loc[df['new_identifier'] == uuid]
            #df, _, _ = change_identifier(df)
            
            data_changed = row['new_identifier']
    
            new_identifier = row['new_identifier']
            print(new_identifier and data_changed)
    
            #old_identifier = str(g.value(record, RICO.identifier))
            #not_same = str(new_identifier) == old_identifier
            #print(not_same)
                
    
            if pd.notna(data_changed) :
                g.remove((record, RICO.identifier, None))  
                changed_identifier = g.add((record, RICO.identifier, Literal(new_identifier)))
                turtle_changed = True     
                log.info('data changed')  
         
            try:
                if turtle_changed:
                    turtle = g.serialize(format="turtle")
                    response = api.update_record(uuid, turtle)
                    if response.status_code == 200:            
                        log.info(f"Turtle succesfully updated for row: {uuid}")  
                        if response.status_code != 200:
                            time.sleep(3)
                            #response = api.get_record(uuid)
                            if response.status_code != 200:
                                log.error(f"Updating failed for {uuid}")
         
                else:           
                    log.error(f"Turtle NOT updated for row:  {uuid}")
                    
    
            except Exception as e:
                log.info(f'Failed filtering noise on the date : {e}', exc_info=True) 
                log.error(f'Error while filtering noise {type(e).__name__, e}') 
                template = f"An exception of type {0} occurred. Arguments:\n{1!r}"            
                message = template.format(type(e).__name__, e.args)
                print(message)'''

    if failed:
        output_df = add_server_status(asset_df, failed)
    if ambiguous_records:
        create_csv(ambiguous_records, ambiguous_output_file)
    create_csv(asset_df, asset_file)

if __name__ == '__main__':
    main()