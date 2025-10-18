import requests
import pandas as pd
import asyncio
import aiohttp
from tqdm.asyncio import tqdm
import os


USERNAME = 
PASSWORD = 

# ===================== Авторизация =====================
def login(username, password):
    url = "https://eotinish.gov.kz/api/public/v1/login"
    payload = {"username": username, "password": password}
    headers = {"Content-Type": "application/json"}
    response = requests.post(url, json=payload, headers=headers)
    return "Bearer " + response.json()["accessToken"]


# ===================== Универсальная загрузка =====================
async def fetch_page_unified(
    session,
    auth_token,
    page,
    size,
    date_from=None,
    date_to=None,
    states=None,
    appeal_type=None,
    registry_mode=None,
    language=None,
    search=None,
    forwarded=None,
    has_lawsuit=None,
):
    """
    Универсальный запрос:
    - Старый эндпоинт: /api/private/v2/appeals/{appeal_type}/search
    - Новый эндпоинт: /api/private/v1/pa/appeals/search
    """

    if appeal_type:
        # старый эндпоинт
        url = f"https://eotinish.gov.kz/api/private/v2/appeals/{appeal_type}/search"
    else:
        # новый эндпоинт
        url = "https://eotinish.gov.kz/api/private/v1/pa/appeals/search"

    params = {
        "page": page,
        "size": size,
        "sort": ["deadline,ASC", "id,asc"],
    }

    # старый эндпоинт
    if appeal_type:
        if date_from:
            params["dateFrom"] = date_from
        if date_to:
            params["dateTo"] = date_to
        if states:
            params["states"] = states
        if forwarded:
            params["forwarded"] = forwarded
        if has_lawsuit:
            params["hasLawsuit"] = has_lawsuit

    # новый эндпоинт
    else:
        if date_from:
            params["startDate"] = date_from
        if date_to:
            params["endDate"] = date_to
        if registry_mode:
            params["registryMode"] = registry_mode
        if language:
            params["language"] = language
        if search:
            params["search"] = search

    headers = {"Authorization": auth_token}

    try:
        async with session.get(url, params=params, headers=headers) as resp:
            if resp.status == 200:
                return await resp.json()
            else:
                return {
                    "_url":url,
                    "_params":params,
                    "_http_error": resp.status,
                    "_text": await resp.text(),
                    "_page": page,
                }
    except Exception as e:
        return {"_error": str(e), "_page": page}


async def fetch_appeals_unified(
    auth_token,
    appeal_type=None,
    date_from=None,
    date_to=None,
    states=None,
    search=None,
    size=1000,
    registry_mode=None,
    language=None,
    forwarded=None,
    has_lawsuit=None,
):
    """
    Универсальная загрузка обращений
    """
    async with aiohttp.ClientSession() as session:
        first = await fetch_page_unified(
            session,
            auth_token,
            0,
            size,
            date_from=date_from,
            date_to=date_to,
            states=states,
            appeal_type=appeal_type,
            registry_mode=registry_mode,
            language=language,
            search=search,
            forwarded=forwarded,
            has_lawsuit=has_lawsuit,
        )

        if not first or "content" not in first:
            print("Ошибка: не удалось получить первую страницу")
            print(first)
            return []

        total_elements = first.get("totalElements", len(first["content"]))
        page_size = first.get("size", size)
        total_pages = (total_elements + page_size - 1) // page_size

        print(f"Всего элементов: {total_elements}, страниц: {total_pages}")

        tasks = [
            fetch_page_unified(
                session,
                auth_token,
                page,
                size,
                date_from=date_from,
                date_to=date_to,
                states=states,
                appeal_type=appeal_type,
                registry_mode=registry_mode,
                language=language,
                search=search,
                forwarded=forwarded,
                has_lawsuit=has_lawsuit,
            )
            for page in range(total_pages)
        ]

        results = []
        for coro in tqdm(asyncio.as_completed(tasks), total=total_pages, desc="Страницы"):
            data = await coro
            if data and "content" in data:
                results.extend(data["content"])

        print(f"Итого получено {len(results)} обращений")
        return results


# ===================== Решения =====================
async def fetch_decision(session, appeal_id, auth_token):
    url = f"https://eotinish.gov.kz/api/private/v1/pa/appeals/{appeal_id}/decision"
    headers = {"Authorization": auth_token}

    try:
        async with session.get(url, headers=headers) as resp:
            if resp.status == 200:
                return await resp.json()
            else:
                return {"_http_error": resp.status, "_text": await resp.text()}
    except Exception as e:
        return {"_error": str(e)}


async def add_decisions_async(df, auth_token, batch_size=200):
    results = []
    total = df.shape[0]

    async with aiohttp.ClientSession() as session:
        for start in tqdm(range(0, total, batch_size), desc="Батчи"):
            end = min(start + batch_size, total)
            batch_ids = df.iloc[start:end]["id"].tolist()

            tasks = [fetch_decision(session, appeal_id, auth_token) for appeal_id in batch_ids]
            batch_results = await asyncio.gather(*tasks, return_exceptions=True)
            results.extend(batch_results)

    df = df.copy()
    df["decision"] = results
    return df


# ===================== Утилиты =====================
def parse_history(history_list):
    key_word = 'Переадресовано из Государственное учреждение "Министерство здравоохранения Республики Казахстан"'
    res = {"general": None, "organization": None, "sign": None}
    for hist in history_list:
        if 'FORWARD' in hist.get('type', '') and key_word in hist.get('systemMessageRu', ''):
            res["general"] = hist.get("systemMessageRu")
            res["organization"] = hist.get("forwardInfo", [{}])[0].get("organization", {}).get("nameRu")
        if hist.get("type") == "FORWARD_SIGNED":
            res["sign"] = hist.get("systemMessageRu").replace('Подписано: ','')
    return pd.Series(res)

def make_readable(df):
    if "decision" in df.columns:
        df["Подписант"] = df["decision"].apply(
            lambda x: x["signer"]["name"]
            if isinstance(x, dict) and "signer" in x and isinstance(x["signer"], dict)
            else None
        )
    else:
        df["Подписант"] = None

    df['sid'] = "https://eotinish.gov.kz/appeal/view/" + df['sid']
    rename_map = {
        "sid": "ссылка",
        "regNumber": "Номер обращения",
        "executorFio": "Ответственный специалист",
        "startDate": "Дата подачи",
        "finishDate": "Дата ответа",
        "deadline": "Осталось дней",
        "appealTypeNameRu": "Вид обращения",
        "issueSubCategoryNameRu": "Подкатегория",
        "description": "Описание",
        "Подписант": "Подписант",
        "general_forward":"Описание переадресации",
        "organization_forward":"Организация переадресации", 
        "sign_forward":"Подписант переадресации",

    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})
    keep_cols = [
        "ссылка",
        "Номер обращения",
        "Ответственный специалист",
        "Дата подачи",
        "Дата ответа",
        "Осталось дней",
        "Вид обращения",
        "Подкатегория",
        "Описание",
        "Подписант",
        "Описание переадресации",
        "Организация переадресации", 
        "Подписант переадресации",
    ]
    keep_cols = [col for col in keep_cols if col in df.columns]

    return df[keep_cols]


# ===================== Репорты =====================
async def get_report_rassmotreno_go(date_from, date_to, decisions=False):
    """
    РАССМОТРЕНО в ГО (старый эндпоинт, только FINISHED)
    """
    auth_token = login(USERNAME, PASSWORD)
    appeals = await fetch_appeals_unified(
        auth_token,
        appeal_type="incoming",
        date_from=date_from,
        date_to=date_to,
        states="FINISHED",
        has_lawsuit="false",
        size=1000,
    )
    df = pd.DataFrame(appeals)
    if decisions:
        df = await add_decisions_async(df, auth_token)
    return df


async def get_report_ostatok(date_from, date_to):
    """
    ОСТАТОК НА РАССМОТРЕНИИ (старый эндпоинт)
    """
    auth_token = login(USERNAME, PASSWORD)
    states = ",".join([
        "IN_PROGRESS", "ON_SIGNING", "ON_SIGNING_FORWARD", "ON_SIGNING_UPWARD",
        "ON_SIGNING_EXTERNAL_FORWARD", "ON_AGREEING", "ON_AGREEING_FORWARD",
        "ON_AGREEING_UPWARD", "ON_AGREEING_EXTERNAL_FORWARD",
        "CHECK_63_FIX", "CHECK_93_FIX", "WAIT_HEARING"
    ])
    appeals = await fetch_appeals_unified(
        auth_token,
        appeal_type="incoming",
        date_from=date_from,
        date_to=date_to,
        states=states,
        has_lawsuit="false",
        size=1000,
    )
    return pd.DataFrame(appeals)


async def get_report_perenapravleno(date_from, date_to, decisions=False):
    """
    ПЕРЕНАПРАВЛЕНО (новый эндпоинт через registryMode=MY_ORG_FORWARDED_TASK)
    """
    auth_token = login(USERNAME, PASSWORD)
    search = "currentWorkingState:NEW'IN_PROGRESS'ON_AGREEING'ON_SIGNING'FINISHED'CHECK_63_FIX'CHECK_93_FIX'ON_AGREEING_FORWARD'ON_SIGNING_FORWARD'ON_AGREEING_UPWARD'ON_SIGNING_UPWARD'WAIT_HEARING'REVOKED'REVOKING'ON_AGREEING_PROLONG'ON_SIGNING_PROLONG'ON_AGREEING_EXTERNAL_FORWARD'ON_SIGNING_EXTERNAL_FORWARD'EXTERNAL_FORWARD'EXTERNAL_FORWARD_REGISTERED'EXTERNAL_FORWARD_NOT_VALID'EXTERNAL_FORWARD_DELIVERED'EXTERNAL_FORWARD_EXECUTION'EXTERNAL_FINISHED'EXTERNAL_FORWARD_DELIVERED_WITH_ERROR'ON_SIGNING_REGISTRAR_EXTERNAL_FORWARD'EXTERNAL_FORWARD_REVOKED"
    appeals = await fetch_appeals_unified(
        auth_token,
        date_from=date_from + "T00:00:00.000Z",
        date_to=date_to + "T00:00:00.000Z",
        registry_mode="MY_ORG_FORWARDED_TASK",
        language="RUSSIAN",
        search=search,
        size=20,
    )
    df = pd.DataFrame(appeals)
    if decisions:
        df = await add_decisions_async(df, auth_token)
    df[["general_forward", "organization_forward", "sign_forward"]] = df["history"].apply(parse_history)
    return df


