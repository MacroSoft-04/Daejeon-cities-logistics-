"""
====================================================================
* Author: Minseo Kim
* Data: data/processed/tradedata_dj_2020_2025.csv (관세청 무역통계)
* Chart: exports above the axis, imports below, stacked by commodity group,
  with the trade balance drawn on the same scale. Splitting these into two
  charts hid the fact that the two sides are driven by different commodities.
* Grouping: the two flows are collapsed into one shared set of four groups.
  Ranking each side separately would put different commodities in the same
  colour and make the panels uncomparable.
* Output: output/02_trade_diverging.jpg
====================================================================
"""

# %%
# 1. Imports and configuration
from pathlib import Path

import sys
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import plotly.express as px
from statsmodels.tsa.stattools import acf

# %%
# 2. Load and prepare data
NOTEBOOK_DIR = Path(__file__).resolve().parents[0]
BASE_DIR = NOTEBOOK_DIR.parent

sys.path.insert(0, str(BASE_DIR / "src"))
from core.utils_chart import PALETTE, save, use_korean_font

data_dir = BASE_DIR / "data" / "processed"
FILE_PATH = data_dir / "kita_regional_monthly_4_added.csv"
df = pd.read_csv(FILE_PATH, parse_dates=["연월"])
national = df[df["지역명"] == "전국"].set_index("연월").sort_index()
df = df[df["지역명"] == "대전"].set_index("연월").sort_index()

test_year = df.index.year.max()
valid_years = range(test_year - 3, test_year)

REGIME_START = "2020-01"
print(df.columns)

use_korean_font()


# %%
# 3. chart_1 : line for every year
def plot_line_chart(df: pd.DataFrame, col: str = "수출액_백만불"):
    fig, ax = plt.subplots(figsize=(12, 5))
    ax.plot(df.index, df[col], color=PALETTE["primary"], linewidth=1.5)
    ax.axvline(
        pd.Timestamp(REGIME_START),
        color=PALETTE["accent"],
        linestyle="--",
        label="구조 변화 기준 시점",
    )
    start, end = df.index.min(), df.index.max()
    ax.set_title(f"대전 월별 수출액 ({start:%Y.%m}~{end:%Y.%m})")
    ax.set_ylabel("수출액 (백만 달러)")
    ax.legend()
    return fig


fig = plot_line_chart(df)
plt.show()


# %%
# 4. chart_2 : seasonal boxplot
def keep_complete_years(df: pd.DataFrame) -> pd.DataFrame:
    # The seasonal index divides by each year's mean; a partial year's mean
    # covers only some months, which would distort every index value in it.
    months_per_year = df.groupby(df.index.year).size()
    complete_years = months_per_year[months_per_year == 12].index
    return df[df.index.year.isin(complete_years)]


def plot_seasonal_boxplot(df: pd.DataFrame, col: str = "수출액_백만불"):
    df = keep_complete_years(df)
    # Dividing by the same year's mean removes the long-run trend,
    # so each box shows only within-year seasonality.
    year_mean = df.groupby(df.index.year)[col].transform("mean")
    seasonal_index = df[col] / year_mean * 100

    months = range(1, 13)
    data = [seasonal_index[df.index.month == m] for m in months]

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
    start, end = df.index.min(), df.index.max()
    ax.set_title(f"대전 월별 수출 계절지수 분포 ({start:%Y}~{end:%Y})")
    ax.set_ylabel("계절지수 (연평균 = 100)")
    return fig


fig = plot_seasonal_boxplot(df)
plt.show()


# %%
# 5. chart_3 : monthly correlation chart
def autocorr_by_lag(s: pd.Series, max_lag: int) -> pd.Series:
    # Textbook ACF (global mean, 1/n scaling) so the bars match the ±1.96/√n white-noise band.
    values = acf(s, nlags=max_lag, fft=False)[1:]
    return pd.Series(values, index=range(1, max_lag + 1))


def plot_autocorrelation(
    df: pd.DataFrame, col: str = "수출액_백만불", max_lag: int = 24
):
    # Feature choices must come from training data only; looking at the
    # validation/test years here would leak them into the model design.
    train = df[df.index.year < min(valid_years)]
    raw = train[col]
    # Differencing removes the long-run trend, which otherwise pushes every
    # lag's autocorrelation near 1 and hides the seasonal spike.
    diffed = raw.diff().dropna()
    # Year-over-year differencing removes both the trend and any stable
    # monthly pattern, so what remains shows whether seasonal shocks repeat.
    seasonal_diff = raw.diff(12).dropna()

    panels = [
        (raw, "원계열"),
        (diffed, "전월 대비 차분"),
        (seasonal_diff, "전년 동월 대비 차분"),
    ]

    fig, axes = plt.subplots(1, 3, figsize=(21, 5), sharey=True)
    for ax, (series, label) in zip(axes, panels):
        acf = autocorr_by_lag(series, max_lag)
        colors = [
            PALETTE["accent"] if lag == 12 else PALETTE["primary"] for lag in acf.index
        ]
        ax.bar(acf.index, acf.values, color=colors, width=0.7)

        # Approximate 95% band for a series with no autocorrelation.
        band = 1.96 / np.sqrt(len(series))
        ax.axhspan(-band, band, color=PALETTE["muted"], alpha=0.2)
        ax.axhline(0, color=PALETTE["muted"], linewidth=1)

        ax.set_xticks(acf.index)
        ax.set_title(label)
        ax.set_xlabel("시차 (개월)")

    axes[0].set_ylabel("자기상관계수")
    start, end = train.index.min(), train.index.max()
    fig.suptitle(
        f"대전 월별 수출액 시차별 자기상관 (학습 기간 {start:%Y.%m}~{end:%Y.%m})"
    )
    fig.tight_layout()
    return fig


fig = plot_autocorrelation(df)
plt.show()


# %%
# 6. chart_4 : Yearly unit price
def yearly_unit_price(
    frame: pd.DataFrame,
    value_col: str = "수출액_백만불",
    weight_col: str = "수출중량_천톤",
) -> pd.Series:
    # Ratio of yearly sums, not a mean of monthly prices, so heavy months count
    # in proportion to their tonnage. Million USD / thousand tonnes = USD per kg.
    yearly = frame.groupby(frame.index.year)[[value_col, weight_col]].sum()
    return yearly[value_col] / yearly[weight_col]


def plot_unit_price_vs_national(df: pd.DataFrame, national: pd.DataFrame):
    # A partial year mixes only some months' products, so its price isn't
    # comparable to full years.
    dj = yearly_unit_price(keep_complete_years(df))
    nt = yearly_unit_price(keep_complete_years(national))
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

    start, end = dj.index.min(), dj.index.max()
    fig.suptitle(f"대전·전국 연도별 수출단가 비교 ({start}~{end})")
    fig.tight_layout()
    return fig


fig = plot_unit_price_vs_national(df, national)
plt.show()

# %%
