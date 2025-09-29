import streamlit as st
import pandas as pd
import json
import hashlib
import os
from itertools import product

# -------------------------
# ユーティリティ
# -------------------------

def make_hash_id(data: dict, length: int = 16) -> str:
    """JSON全体からハッシュIDを生成"""
    json_str = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(json_str.encode()).hexdigest()[:length]

def flatten_json(y, prefix=""):
    """可変深度JSONをフラット化し、列順を value → keys → type → condition → new_val に揃える"""
    out = []

    def flatten(x, name=""):
        if isinstance(x, dict):
            for k, v in x.items():
                flatten(v, f"{name}.{k}" if name else k)
        else:
            out.append((name, x))

    flatten(y, prefix)

    rows = []
    max_depth = 0
    for k, v in out:
        keys = k.split(".")
        max_depth = max(max_depth, len(keys))
        rows.append((keys, v))

    data_rows = []
    for keys, v in rows:
        row = {}
        # value は左端
        row["value"] = v
        # key1〜keyN を右に並べる
        for i, key in enumerate(keys):
            row[f"key{i+1}"] = key
        # type, condition, new_val
        row["type"] = type(v).__name__
        row["condition"] = "Fixed"
        row["new_val"] = v
        data_rows.append(row)

    # 列順を指定
    key_cols = [f"key{i+1}" for i in range(max_depth)]
    cols = ["value"] + key_cols + ["type", "condition", "new_val"]

    df = pd.DataFrame(data_rows)
    # 存在しない key 列を追加して順序を揃える
    for col in key_cols:
        if col not in df.columns:
            df[col] = ""
    df = df[cols]

    return df

def nest_json(df: pd.DataFrame) -> dict:
    """フラットなCSVをネストJSONに戻す（空キーは無視）"""
    result = {}
    for _, row in df.iterrows():
        if row["condition"] == "Delete":
            continue

        # 空でない key だけ取り出す
        keys = [row[col] for col in df.columns if col.startswith("key") and pd.notna(row[col]) and row[col] != ""]

        if not keys:
            continue  # キーが全くない行はスキップ

        # Modify, Fixed, Multiple, ByConditionName は new_val で上書き
        if row["condition"] in ["Modify", "Fixed", "ByConditionName", "Multiple"]:
            val = row["new_val"]
        else:
            val = row["value"]

        d = result
        for k in keys[:-1]:
            d = d.setdefault(k, {})
        d[keys[-1]] = val
    return result

def expand_multiple(df: pd.DataFrame):
    """Multiple条件を展開してDataFrameのリストを生成"""
    multiple_cols = []
    for idx, row in df.iterrows():
        if row["condition"] == "Multiple":
            values = [v.strip() for v in str(row["new_val"]).split(",")]
            multiple_cols.append((idx, values))

    if not multiple_cols:
        return [df.copy()]

    all_combinations = list(product(*[vals for _, vals in multiple_cols]))
    expanded_dfs = []

    for combo in all_combinations:
        new_df = df.copy()
        for (idx, _), val in zip(multiple_cols, combo):
            new_df.at[idx, "new_val"] = val
            new_df.at[idx, "condition"] = "Fixed"
        expanded_dfs.append(new_df)

    return expanded_dfs

def apply_byconditionname(nested: dict, hash_id: str):
    """ByConditionNameの置換処理"""
    def replace_case(obj):
        if isinstance(obj, dict):
            return {k: replace_case(v) for k, v in obj.items()}
        elif isinstance(obj, str) and "{case}" in obj:
            return obj.replace("{case}", hash_id)
        else:
            return obj
    return replace_case(nested)

# -------------------------
# Streamlit アプリ
# -------------------------

st.title("条件生成・展開アプリ")

uploaded_file = st.file_uploader("JSONまたはCSVをアップロード", type=["json", "csv"])

if uploaded_file:
    filename = uploaded_file.name

    # JSON or CSV をDataFrameに変換
    if filename.endswith(".json"):
        data = json.load(uploaded_file)
        df = flatten_json(data)
    else:
        df = pd.read_csv(uploaded_file)

    st.subheader("編集可能な条件テーブル")
    edited_df = st.data_editor(
        df,
        num_rows="dynamic",
        column_config={
            "condition": st.column_config.SelectboxColumn(
                "Condition",
                options=["Fixed", "Multiple", "Delete", "ByConditionName", "Modify"],
                default="Fixed",
                editable=True  # 編集可能に
            ),
            "new_val": st.column_config.TextColumn(
                "New Value",
                editable=True  # ここを明示的に True にする
            )
        },
        use_container_width=True
    )


    output_dir = st.text_input("出力先フォルダを指定（必須）", value="")  # デフォルトなし

    if st.button("保存"):
        if not output_dir.strip():
            st.error("出力先フォルダを入力してください。")
        else:
            os.makedirs(output_dir, exist_ok=True)

            # Multiple 展開
            expanded_dfs = expand_multiple(edited_df)

            for i, df_expanded in enumerate(expanded_dfs):
                nested = nest_json(df_expanded)

                # ハッシュID生成
                hash_id = make_hash_id(nested)

                # ByConditionNameの置換
                nested = apply_byconditionname(nested, hash_id)

                # 保存先フォルダ
                target_dir = os.path.join(output_dir, hash_id)
                os.makedirs(target_dir, exist_ok=True)

                # JSON保存
                json_path = os.path.join(target_dir, filename.replace(".csv", ".json"))
                with open(json_path, "w", encoding="utf-8") as f:
                    json.dump(nested, f, ensure_ascii=False, indent=2)

                # CSV保存（Multiple→Fixedに正規化済み）
                csv_path = os.path.join(target_dir, filename.replace(".json", ".csv"))
                df_expanded.to_csv(csv_path, index=False, encoding="utf-8")

            st.success(f"{len(expanded_dfs)} 件の条件を展開し保存しました！ → {output_dir}")
