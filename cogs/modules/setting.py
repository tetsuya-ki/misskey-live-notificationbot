import os,discord
from os.path import join, dirname
from dotenv import load_dotenv
from logging import DEBUG, INFO, WARNING, ERROR

def if_env(string:str, none_is_false:bool=True):
    '''
    strをTrue／Falseに変換(NoneのときはデフォルトはFalse(none_is_falseをFalseとすればTrueになる))
    '''
    if string is None:
        if none_is_false:
            return False
        else:
            return True
    elif string.upper() == 'TRUE':
        return True
    else:
        return False

def get_log_level(string:str):
    '''
    ログレベルを設定(Noneや無効のときはWARNING)
    '''
    if string is None:
        return WARNING

    upper_str = string.upper()
    if upper_str == 'DEBUG':
        return DEBUG
    elif upper_str == 'INFO':
        return INFO
    elif upper_str == 'ERROR':
        return ERROR
    else:
        return WARNING

def num_env(string:str):
    '''
    strをintに変換(Noneのときは0)
    '''
    if string is None or not string.isdecimal():
        return 0
    else:
        return int(string)

def add_path_env(string:str):
    path = '/handler'
    if not string.endswith(path):
        return string + path
    else:
        return string

def split_guild_env(str):
    guilds = []
    if str is None or str == '':
        pass
    elif not ';' in str:
        guilds.append(discord.Object(str))
    else:
        guilds = list(map(discord.Object, str.split(';')))
    return guilds

# 環境変数をファイルから読み込む
load_dotenv(verbose=True)
dotenv_path = join(dirname(__file__), 'files' + os.sep + '.env')
load_dotenv(dotenv_path)

MISSKEY_URL = os.environ.get('MISSKEY_URL')
MISSKEY_TOKEN = os.environ.get('MISSKEY_TOKEN')
LOG_LEVEL = get_log_level(os.environ.get('LOG_LEVEL'))
YOUTUBE_FEEDS_URL = os.environ.get('YOUTUBE_FEEDS_URL')
YOUTUBE_XML_URL = os.environ.get('YOUTUBE_XML_URL')
YOUTUBE_VIDEO_URL = os.environ.get('YOUTUBE_VIDEO_URL')
CALLBACK_URL = add_path_env(os.environ.get('CALLBACK_URL'))
OVERDUE_DATE_NUM = num_env(os.environ.get('OVERDUE_DATE_NUM', '1'))
PORT = num_env(os.environ.get('PORT', '8080')) #よくわからないがどうしても3007で認識してしまう
#PORT = 8080
NG_MAX_COUNT = num_env(os.environ.get('NG_MAX_COUNT', '20'))
DESCRIPTION_LENGTH = num_env(os.environ.get('DESCRIPTION_LENGTH', '150'))
EXCLUDE_NICONICO = if_env(os.environ.get('EXCLUDE_NICONICO'))
PUBSUB_SUBSCRIBE_EXECUTE_FIRST = if_env(os.environ.get('PUBSUB_SUBSCRIBE_EXECUTE_FIRST'), False)