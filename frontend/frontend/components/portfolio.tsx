"use client";

import { useEffect, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";

type Holding = {
  code: string;
  name: string;
  quantity: number;
  cost_price: number;
  current_price: number;
};

// 空表单的初始值，方便重置
const emptyForm = {
  code: "",
  name: "",
  quantity: "",
  cost_price: "",
  current_price: "",
};

function formatNumber(n: number) {
  return n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function Portfolio() {
  const [holdings, setHoldings] = useState<Holding[]>([]);
  const [form, setForm] = useState(emptyForm);
  const [loading, setLoading] = useState(true); // 初次加载中
  const [error, setError] = useState("");       // 提交/加载的错误提示
  const [editingCode, setEditingCode] = useState<string | null>(null); // 正在编辑的股票代码

  // 拉取持仓列表
  async function fetchHoldings() {
    try {
      setLoading(true);
      const res = await fetch("http://localhost:8000/api/holdings", {
        headers: { ...AUTH_HEADERS },
      });
      const data = await res.json();
      setHoldings(data);
      setError("");
    } catch (e) {
      setError("加载失败：请确认后端已启动 (localhost:8000)");
    } finally {
      setLoading(false);
    }
  }

  // 页面挂载时拉一次
  useEffect(() => {
    fetchHoldings();
  }, []);

  // 输入框通用更新
  function handleChange(key: keyof typeof emptyForm, value: string) {
    setForm((f) => ({ ...f, [key]: value }));
  }

  // 进入编辑模式：把该行数据填入表单，切换提交目标
  function handleEdit(h: Holding) {
    setEditingCode(h.code);
    setForm({
      code: h.code,
      name: h.name,
      quantity: String(h.quantity),
      cost_price: String(h.cost_price),
      current_price: String(h.current_price),
    });
    setError("");
  }

  // 退出编辑模式：还原表单
  function handleCancelEdit() {
    setEditingCode(null);
    setForm(emptyForm);
    setError("");
  }

  // 提交（添加 or 更新，由 editingCode 决定走哪个接口）
  async function handleSubmit() {
    if (!form.code || !form.name || !form.quantity || !form.cost_price || !form.current_price) {
      setError("所有字段都要填");
      return;
    }
    const payload = {
      code: form.code,
      name: form.name,
      quantity: Number(form.quantity),
      cost_price: Number(form.cost_price),
      current_price: Number(form.current_price),
    };
    try {
      const isEdit = editingCode !== null;
      const res = await fetch(
        isEdit ? "http://localhost:8000/api/changeHoldings" : "http://localhost:8000/api/holdings",
        {
          method: "POST",
          headers: { "Content-Type": "application/json", ...AUTH_HEADERS },
          body: JSON.stringify(payload),
        }
      );
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        // 兼容两种错误返回：HTTPException 的 detail / 业务层的 {ok:false, msg}
        setError(json.detail || json.msg || (isEdit ? "更新失败" : "添加失败"));
        return;
      }
      handleCancelEdit();
      await fetchHoldings(); // 重新拉取列表
    } catch (e) {
      setError("提交失败：网络错误");
    }
  }

  // 删除持仓
  async function handleDelete(code: string, name: string) {
    if (!window.confirm(`确定删除 ${name} (${code}) 吗？`)) return;
    try {
      const res = await fetch(`http://localhost:8000/api/delHoldings/${code}`, {
        method: "DELETE",
        headers: { ...AUTH_HEADERS },
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(json.detail || json.msg || "删除失败");
        return;
      }
      await fetchHoldings();
    } catch (e) {
      setError("删除失败：网络错误");
    }
  }

  const totalCost = holdings.reduce((s, h) => s + h.quantity * h.cost_price, 0);
  const totalValue = holdings.reduce((s, h) => s + h.quantity * h.current_price, 0);
  const totalProfit = totalValue - totalCost;
  const profitPercent = totalCost > 0 ? (totalProfit / totalCost) * 100 : 0;

  return (
    <div className="h-full overflow-y-auto px-6 py-6">
      {/* 资产概览 */}
      <div className="mb-6 grid grid-cols-3 gap-4">
        <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
          <p className="text-sm text-gray-500">总市值</p>
          <p className="mt-1 text-2xl font-semibold">¥{formatNumber(totalValue)}</p>
        </div>
        <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
          <p className="text-sm text-gray-500">持仓盈亏</p>
          <p className={`mt-1 text-2xl font-semibold ${totalProfit >= 0 ? "text-red-500" : "text-green-500"}`}>
            {totalProfit >= 0 ? "+" : ""}¥{formatNumber(totalProfit)}
          </p>
        </div>
        <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
          <p className="text-sm text-gray-500">收益率</p>
          <p className={`mt-1 text-2xl font-semibold ${profitPercent >= 0 ? "text-red-500" : "text-green-500"}`}>
            {profitPercent >= 0 ? "+" : ""}
            {profitPercent.toFixed(2)}%
          </p>
        </div>
      </div>

      {/* 添加持仓表单 */}
      <div className="mb-6 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
        <h2 className="mb-4 font-medium text-gray-800">
          {editingCode ? `编辑持仓 ${editingCode}` : "添加持仓"}
        </h2>
        <div className="flex flex-wrap gap-3">
          <input
            className="w-28 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            placeholder="代码 600519"
            value={form.code}
            onChange={(e) => handleChange("code", e.target.value)}
          />
          <input
            className="w-28 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            placeholder="名称 贵州茅台"
            value={form.name}
            onChange={(e) => handleChange("name", e.target.value)}
          />
          <input
            className="w-24 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            placeholder="数量"
            type="number"
            value={form.quantity}
            onChange={(e) => handleChange("quantity", e.target.value)}
          />
          <input
            className="w-28 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            placeholder="成本价"
            type="number"
            step="0.01"
            value={form.cost_price}
            onChange={(e) => handleChange("cost_price", e.target.value)}
          />
          <input
            className="w-28 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            placeholder="现价"
            type="number"
            step="0.01"
            value={form.current_price}
            onChange={(e) => handleChange("current_price", e.target.value)}
          />
          <button
            onClick={handleSubmit}
            className="rounded-lg bg-blue-500 px-4 py-2 text-sm font-medium text-white hover:bg-blue-600"
          >
            {editingCode ? "保存修改" : "添加"}
          </button>
          {editingCode && (
            <button
              onClick={handleCancelEdit}
              className="rounded-lg bg-gray-100 px-4 py-2 text-sm font-medium text-gray-600 hover:bg-gray-200"
            >
              取消
            </button>
          )}
        </div>
        {error && <p className="mt-3 text-sm text-red-500">{error}</p>}
      </div>

      {/* 持仓明细表格 */}
      <div className="overflow-hidden rounded-2xl bg-white shadow-sm ring-1 ring-gray-100">
        <div className="flex items-center justify-between px-5 py-4">
          <h2 className="font-medium text-gray-800">持仓明细</h2>
          <span className="text-sm text-gray-400">
            {loading ? "加载中…" : `共 ${holdings.length} 只`}
          </span>
        </div>
        <table className="w-full text-sm">
          <thead>
            <tr className="border-y border-gray-100 bg-gray-50 text-left text-gray-500">
              <th className="px-5 py-3 font-normal">股票</th>
              <th className="px-5 py-3 font-normal">数量（股）</th>
              <th className="px-5 py-3 font-normal">成本价</th>
              <th className="px-5 py-3 font-normal">现价</th>
              <th className="px-5 py-3 font-normal text-right">盈亏</th>
              <th className="px-5 py-3 font-normal text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            {holdings.map((h) => {
              const profit = (h.current_price - h.cost_price) * h.quantity;
              const percent = h.cost_price > 0 ? ((h.current_price - h.cost_price) / h.cost_price) * 100 : 0;
              const positive = profit >= 0;
              return (
                <tr key={h.code} className="border-b border-gray-50 last:border-0 hover:bg-gray-50/50">
                  <td className="px-5 py-4">
                    <div className="font-medium text-gray-800">{h.name}</div>
                    <div className="text-xs text-gray-400">{h.code}</div>
                  </td>
                  <td className="px-5 py-4 text-gray-600">{h.quantity}</td>
                  <td className="px-5 py-4 text-gray-600">{formatNumber(h.cost_price)}</td>
                  <td className="px-5 py-4 text-gray-600">{formatNumber(h.current_price)}</td>
                  <td className={`px-5 py-4 text-right ${positive ? "text-red-500" : "text-green-500"}`}>
                    <div>{positive ? "+" : ""}{formatNumber(profit)}</div>
                    <div className="text-xs">{positive ? "+" : ""}{percent.toFixed(2)}%</div>
                  </td>
                  <td className="px-5 py-4 text-right">
                    <button
                      onClick={() => handleEdit(h)}
                      className="mr-2 rounded-md bg-blue-50 px-2.5 py-1 text-xs text-blue-600 hover:bg-blue-100"
                    >
                      编辑
                    </button>
                    <button
                      onClick={() => handleDelete(h.code, h.name)}
                      className="rounded-md bg-red-50 px-2.5 py-1 text-xs text-red-500 hover:bg-red-100"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}