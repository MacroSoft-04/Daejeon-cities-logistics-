"""
====================================================================
* Author: Minseo Kim
* Data: data/processed/kita_regional_monthly_4_added.csv (한국무역협회 K-stat)
* Purpose: one-month-ahead forecast of Daejeon's monthly export value.
  Compares a value-only feature set against one that adds lagged weight
  and unit price, to test whether cargo characteristics improve the forecast.
* Flow: EDA (4 charts) → features → time-ordered split → models → evaluation
* Output: output/ML_1 ~ ML_6 (*.png)
====================================================================
"""

# %%
# 1. Imports and configuration
import sys
from itertools import product
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeRegressor
from statsmodels.tsa.stattools import acf

NOTEBOOK_DIR = Path(__file__).resolve().parent
BASE_DIR = NOTEBOOK_DIR.parent

sys.path.insert(0, str(BASE_DIR / "src"))
from core.utils_chart import PALETTE, save, use_korean_font  # noqa: E402

FILE_PATH = BASE_DIR / "data" / "processed" / "kita_regional_monthly_4_added.csv"
TARGET = "수출액_백만불"
REGIME_START = "2020-01"
RANDOM_STATE = 42

use_korean_font()


def show_and_save(fig, filename: str) -> None:
    # save() closes the figure, so it has to be displayed first.
    plt.show()
    save(fig, filename)


# %%
# 2. Load and prepare data
raw = pd.read_csv(FILE_PATH, parse_dates=["연월"])
national = raw[raw["지역명"] == "전국"].set_index("연월").sort_index()
df = raw[raw["지역명"] == "대전"].set_index("연월").sort_index()

# The last year in the data is usually partial, which makes it a natural
# out-of-sample test period; the three years before it tune the models.
test_year = df.index.year.max()
valid_years = range(test_year - 3, test_year)


def keep_complete_years(frame: pd.DataFrame) -> pd.DataFrame:
    # Yearly statistics (means, ratios of sums) from a partial year cover only
    # some months, so they aren't comparable to full years.
    months_per_year = frame.groupby(frame.index.year).size()
    complete_years = months_per_year[months_per_year == 12].index
    return frame[frame.index.year.isin(complete_years)]


# %%
# 3. EDA 1: monthly export series
def plot_export_series(frame: pd.DataFrame, col: str = TARGET):
    regime_start = pd.Timestamp(REGIME_START)

    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(frame.index, frame[col], color=PALETTE["primary"], linewidth=1.5)
    ax.axvline(
        regime_start,
        color=PALETTE["accent"],
        linestyle="--",
        label=f"구조 변화 기준 시점 ({regime_start:%Y.%m})",
    )

    start, end = frame.index.min(), frame.index.max()
    ax.set_title(f"대전 월별 수출액 ({start:%Y.%m}~{end:%Y.%m})")
    ax.set_ylabel("수출액 (백만 달러)")
    ax.legend()
    return fig


show_and_save(plot_export_series(df), "ML_1_Daejeon_monthly_export.png")


# %%
# 4. EDA 2: seasonal index by month
def plot_seasonal_boxplot(frame: pd.DataFrame, col: str = TARGET):
    frame = keep_complete_years(frame)
    # Dividing by the same year's mean removes the long-run trend,
    # so each box shows only within-year seasonality.
    year_mean = frame.groupby(frame.index.year)[col].transform("mean")
    seasonal_index = frame[col] / year_mean * 100

    months = range(1, 13)
    data = [seasonal_index[frame.index.month == m] for m in months]

    fig, ax = plt.subplots(figsize=(12, 5))
    ax.boxplot(
        data,
        tick_labels=[f"{m}월" for m in months],
        patch_artist=True,
        boxprops=dict(
            facecolor=PALETTE["primary"], alpha=0.3, edgecolor=PALETTE["primary"]
        ),
        medianprops=dict(color=PALETTE["accent"], linewidth=2),
    )
    ax.axhline(100, color=PALETTE["muted"], linestyle="--", linewidth=1)

    start, end = frame.index.min(), frame.index.max()
    ax.set_title(f"대전 월별 수출 계절지수 분포 ({start:%Y}~{end:%Y})")
    ax.set_ylabel("계절지수 (연평균 = 100)")
    return fig


show_and_save(plot_seasonal_boxplot(df), "ML_2_Daejeon_seasonal_index_boxplot.png")


# %%
# 5. EDA 3: autocorrelation by lag
def autocorr_by_lag(s: pd.Series, max_lag: int) -> pd.Series:
    # Textbook ACF (global mean, 1/n scaling) so the bars match the ±1.96/√n white-noise band.
    values = acf(s, nlags=max_lag, fft=False)[1:]
    return pd.Series(values, index=range(1, max_lag + 1))


def plot_autocorrelation(frame: pd.DataFrame, col: str = TARGET, max_lag: int = 24):
    # Feature choices must come from training data only; looking at the
    # validation/test years here would leak them into the model design.
    train = frame[frame.index.year < min(valid_years)]
    series = train[col]
    panels = [
        (series, "원계열"),
        # Differencing removes the long-run trend, which otherwise pushes every
        # lag's autocorrelation near 1 and hides the seasonal spike.
        (series.diff().dropna(), "전월 대비 차분"),
        # Year-over-year differencing removes both the trend and any stable
        # monthly pattern, so what remains shows whether seasonal shocks repeat.
        (series.diff(12).dropna(), "전년 동월 대비 차분"),
    ]

    fig, axes = plt.subplots(1, len(panels), figsize=(21, 5), sharey=True)
    for ax, (panel_series, label) in zip(axes, panels):
        acf_values = autocorr_by_lag(panel_series, max_lag)
        colors = [
            PALETTE["accent"] if lag == 12 else PALETTE["primary"]
            for lag in acf_values.index
        ]
        ax.bar(acf_values.index, acf_values.values, color=colors, width=0.7)

        # Approximate 95% band for a series with no autocorrelation.
        band = 1.96 / np.sqrt(len(panel_series))
        ax.axhspan(-band, band, color=PALETTE["muted"], alpha=0.2)
        ax.axhline(0, color=PALETTE["muted"], linewidth=1)

        ax.set_xticks(acf_values.index)
        ax.set_title(label)
        ax.set_xlabel("시차 (개월)")

    axes[0].set_ylabel("자기상관계수")
    start, end = train.index.min(), train.index.max()
    fig.suptitle(
        f"대전 월별 수출액 시차별 자기상관 (학습 기간 {start:%Y.%m}~{end:%Y.%m})"
    )
    fig.tight_layout()
    return fig


show_and_save(plot_autocorrelation(df), "ML_3_Daejeon_autocorrelation.png")


# %%
# 6. EDA 4: yearly unit price, Daejeon vs national
def yearly_unit_price(
    frame: pd.DataFrame, value_col: str = TARGET, weight_col: str = "수출중량_천톤"
) -> pd.Series:
    # Ratio of yearly sums, not a mean of monthly prices, so heavy months count
    # in proportion to their tonnage. Million USD / thousand tonnes = USD per kg.
    yearly = frame.groupby(frame.index.year)[[value_col, weight_col]].sum()
    return yearly[value_col] / yearly[weight_col]


def plot_unit_price_vs_national(frame: pd.DataFrame, national_frame: pd.DataFrame):
    dj = yearly_unit_price(keep_complete_years(frame))
    nt = yearly_unit_price(keep_complete_years(national_frame))
    ratio = dj / nt
    # Points sit on whole years, so the boundary before the regime year falls halfway between.
    regime_boundary = pd.Timestamp(REGIME_START).year - 0.5

    fig, (ax_top, ax_bottom) = plt.subplots(2, 1, figsize=(12, 8), sharex=True)

    ax_top.plot(
        dj.index,
        dj.values,
        color=PALETTE["accent"],
        linewidth=2,
        marker="o",
        markersize=4,
        label="대전",
    )
    ax_top.plot(
        nt.index,
        nt.values,
        color=PALETTE["primary"],
        linewidth=2,
        linestyle="--",
        label="전국",
    )
    ax_top.set_ylabel("수출단가 (USD/kg)")
    ax_top.set_title("연도별 수출단가")
    ax_top.legend()

    ax_bottom.plot(
        ratio.index,
        ratio.values,
        color=PALETTE["accent"],
        linewidth=2,
        marker="o",
        markersize=4,
    )
    ax_bottom.axhline(1, color=PALETTE["muted"], linewidth=1)
    ax_bottom.set_ylabel("대전 ÷ 전국 (배)")
    ax_bottom.set_title("전국 대비 대전 수출단가 배율")

    for ax in (ax_top, ax_bottom):
        ax.axvline(
            regime_boundary, color=PALETTE["muted"], linestyle=":", linewidth=1.5
        )

    fig.suptitle(f"대전·전국 연도별 수출단가 비교 ({dj.index.min()}~{dj.index.max()})")
    fig.tight_layout()
    return fig


show_and_save(
    plot_unit_price_vs_national(df, national), "ML_4_Daejeon_vs_national_unit_price.png"
)


# %%
# 7. Features
def build_features(frame: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    # KITA reports 0.0 growth in the first year because there is no prior year to
    # compare against; mark it missing so dropna removes it instead of feeding fake zeros.
    yoy = frame["수출_금액증감률"].copy()
    yoy[yoy.index.year == yoy.index.year.min()] = np.nan

    # Every feature is shifted by at least one month: only information available
    # before the forecast month may enter the model.
    y = frame[TARGET]
    X = pd.DataFrame(
        {
            "lag1": y.shift(1),
            "lag3": y.shift(3),
            "lag12": y.shift(12),
            # Shift before rolling, otherwise the window includes the month being predicted.
            "roll3": y.shift(1).rolling(3).mean(),
            "month": frame.index.month,
            "regime": (frame.index >= REGIME_START).astype(int),
            "weight_lag1": frame["수출중량_천톤"].shift(1),
            "price_lag1": frame["수출단가_USD_kg"].shift(1),
            "yoy_growth_lag1": yoy.shift(1),
        },
        index=frame.index,
    ).dropna()
    return X, y.loc[X.index]


X, y = build_features(df)

# Value-only history vs. value + cargo characteristics: comparing these two
# answers the core question of whether weight and unit price add information.
# yoy_growth_lag1 is derived from export value, so it belongs to the value-only set.
base_features = ["lag1", "lag3", "lag12", "roll3", "month", "regime", "yoy_growth_lag1"]
full_features = base_features + ["weight_lag1", "price_lag1"]
FEATURE_SETS = {"base": base_features, "full": full_features}

# %%
# 8. Time-ordered split
train_mask = X.index.year < min(valid_years)
valid_mask = X.index.year.isin(valid_years)
test_mask = X.index.year == test_year

X_train, y_train = X[train_mask], y[train_mask]
X_valid, y_valid = X[valid_mask], y[valid_mask]
X_test, y_test = X[test_mask], y[test_mask]
X_trval = pd.concat([X_train, X_valid])
y_trval = pd.concat([y_train, y_valid])

# Every row must land in exactly one set; a gap or overlap means a mask is wrong.
assert len(X_train) + len(X_valid) + len(X_test) == len(X)

for split_name, part in [("train", X_train), ("valid", X_valid), ("test", X_test)]:
    print(
        f"{split_name:5s}: {part.index.min():%Y-%m} ~ {part.index.max():%Y-%m} ({len(part)} months)"
    )


# %%
# 9. Models
def make_linear(features: list[str]):
    numeric = [f for f in features if f != "month"]
    # As a number, month would make December "12x January"; one-hot gives each
    # month its own effect. Scaling only matters for comparing coefficients.
    preprocess = ColumnTransformer(
        [
            ("month", OneHotEncoder(drop="first"), ["month"]),
            ("num", StandardScaler(), numeric),
        ]
    )
    return make_pipeline(preprocess, LinearRegression())


# (model class, fixed arguments, search grid)
TREE_MODELS = {
    "Decision tree": (
        DecisionTreeRegressor,
        {},
        {"max_depth": [2, 3, 4, 5, 6], "min_samples_leaf": [3, 5, 10]},
    ),
    "Random forest": (
        RandomForestRegressor,
        {"n_estimators": 300, "n_jobs": -1},
        {"max_depth": [3, 5, 8, None], "min_samples_leaf": [1, 3, 5]},
    ),
}


def tune_tree(cls, fixed: dict, grid: dict, features: list[str]) -> dict:
    # Hyperparameters are picked on the validation years only; the test year
    # stays untouched until the final score.
    best_params, best_mae = None, np.inf
    for values in product(*grid.values()):
        params = dict(zip(grid.keys(), values))
        model = cls(random_state=RANDOM_STATE, **fixed, **params)
        model.fit(X_train[features], y_train)
        mae = mean_absolute_error(y_valid, model.predict(X_valid[features]))
        if mae < best_mae:
            best_params, best_mae = params, mae
    return best_params


def fit_and_predict(make_model, features: list[str]):
    valid_pred = make_model().fit(X_train[features], y_train).predict(X_valid[features])
    # Refit on train+valid so the final model has seen the most recent years
    # before forecasting the test year.
    final_model = make_model().fit(X_trval[features], y_trval)
    return valid_pred, final_model.predict(X_test[features]), final_model


rows = []
valid_preds, test_preds = {}, {}
final_models, tuned_params = {}, {}


def record(name: str, fset: str, valid_pred, test_pred) -> None:
    rows.append(
        {
            "model": name,
            "features": fset,
            "valid_MAE": mean_absolute_error(y_valid, valid_pred),
            "valid_RMSE": root_mean_squared_error(y_valid, valid_pred),
            "test_MAE": mean_absolute_error(y_test, test_pred),
            "test_RMSE": root_mean_squared_error(y_test, test_pred),
        }
    )
    valid_preds[(name, fset)] = pd.Series(np.asarray(valid_pred), index=y_valid.index)
    test_preds[(name, fset)] = pd.Series(np.asarray(test_pred), index=y_test.index)


# Seasonal naive needs no fitting: the forecast is the same month last year.
record("Seasonal naive", "-", X_valid["lag12"], X_test["lag12"])

for fset, features in FEATURE_SETS.items():
    valid_pred, test_pred, model = fit_and_predict(
        lambda: make_linear(features), features
    )
    record("Linear regression", fset, valid_pred, test_pred)
    final_models[("Linear regression", fset)] = model

    for name, (cls, fixed, grid) in TREE_MODELS.items():
        params = tune_tree(cls, fixed, grid, features)
        tuned_params[(name, fset)] = params
        print(f"{name} [{fset}] best params: {params}")
        valid_pred, test_pred, model = fit_and_predict(
            lambda: cls(random_state=RANDOM_STATE, **fixed, **params), features
        )
        record(name, fset, valid_pred, test_pred)
        final_models[(name, fset)] = model

results = pd.DataFrame(rows).sort_values("valid_MAE").round(1)
print(results.to_string(index=False))

# %%
# 10. Test-period predictions side by side
check = pd.DataFrame(
    {"actual": y_test, "Seasonal naive": test_preds[("Seasonal naive", "-")]}
)
for name in ["Decision tree", "Linear regression", "Random forest"]:
    check[name] = test_preds[(name, "base")]
print(check.round(0).to_string())

# %%
# 11. Evaluation charts
MODEL_LABELS = {
    "Seasonal naive": "계절성 나이브",
    "Linear regression": "선형 회귀",
    "Decision tree": "결정트리",
    "Random forest": "랜덤 포레스트",
}
FEATURE_LABELS = {
    "lag1": "1개월 전 수출액",
    "lag3": "3개월 전 수출액",
    "lag12": "12개월 전 수출액",
    "roll3": "최근 3개월 평균",
    "month": "월",
    "regime": "구조 변화 플래그",
    "weight_lag1": "전월 수출중량",
    "price_lag1": "전월 수출단가",
    "yoy_growth_lag1": "전월 전년동월비 증감률",
}


def plot_predictions():
    actual = pd.concat([y_valid, y_test])
    # The decision tree is left out: it predicts a near-constant value, which the
    # linear regression line already illustrates.
    styles = {
        ("Seasonal naive", "-"): dict(color=PALETTE["muted"], linestyle="--"),
        ("Linear regression", "base"): dict(color=PALETTE["primary"]),
        ("Random forest", "base"): dict(color=PALETTE["accent"]),
    }

    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(
        actual.index,
        actual.values,
        color=PALETTE["text"],
        linewidth=2.5,
        label="실제값",
    )
    for key, style in styles.items():
        pred = pd.concat([valid_preds[key], test_preds[key]])
        ax.plot(
            pred.index, pred.values, linewidth=1.5, label=MODEL_LABELS[key[0]], **style
        )

    # Valid-period predictions come from models trained on train only, test-period
    # ones from models refit on train+valid; shading marks where that switch happens.
    boundary = y_valid.index.max() + (y_test.index.min() - y_valid.index.max()) / 2
    ax.axvspan(
        boundary,
        actual.index.max(),
        color=PALETTE["muted"],
        alpha=0.15,
        label="테스트 기간",
    )

    start, end = actual.index.min(), actual.index.max()
    ax.set_title(f"대전 월별 수출액 실제값과 모델별 예측값 ({start:%Y.%m}~{end:%Y.%m})")
    ax.set_ylabel("수출액 (백만 달러)")
    ax.legend(ncol=5, loc="upper left")
    return fig


show_and_save(plot_predictions(), "ML_5_predicted_vs_actual.png")


# %%
def plot_permutation_importance(fset: str = "full"):
    features = FEATURE_SETS[fset]
    cls, fixed, _ = TREE_MODELS["Random forest"]
    params = tuned_params[("Random forest", fset)]
    # Importance must be measured on months the model never trained on; the final
    # model already saw the validation years, so refit on train only.
    model = cls(random_state=RANDOM_STATE, **fixed, **params).fit(
        X_train[features], y_train
    )

    result = permutation_importance(
        model,
        X_valid[features],
        y_valid,
        scoring="neg_mean_absolute_error",
        n_repeats=30,
        random_state=RANDOM_STATE,
    )
    importance = pd.Series(result.importances_mean, index=features).sort_values()
    spread = pd.Series(result.importances_std, index=features).loc[importance.index]

    colors = [
        PALETTE["accent"] if f in ("weight_lag1", "price_lag1") else PALETTE["primary"]
        for f in importance.index
    ]
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.barh(
        [FEATURE_LABELS[f] for f in importance.index],
        importance.values,
        xerr=spread.values,
        color=colors,
    )
    ax.axvline(0, color=PALETTE["muted"], linewidth=1)
    ax.set_xlabel("특성을 무작위로 섞었을 때 MAE 증가 (백만 달러)")
    ax.set_title(
        f"랜덤 포레스트 특성별 순열 중요도 (검증 기간 {min(valid_years)}~{max(valid_years)})"
    )
    return fig


show_and_save(plot_permutation_importance(), "ML_6_permutation_importance.png")
