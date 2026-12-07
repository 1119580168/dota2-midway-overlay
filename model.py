"""Transparent approximation built from the installed client item trees."""
from collections import Counter
from dataclasses import dataclass
from math import log

import numpy as np


@dataclass(frozen=True)
class Offer:
    item: str
    weight: float
    remaining: int
    detail: str
    probability: float | None = None


@dataclass(frozen=True)
class PurchasePlan:
    costs: tuple[int, ...]
    children: tuple[tuple[str, 'PurchasePlan'], ...] = ()
    basics: tuple[str, ...] = ()
    recipe_index: int | None = None
    scroll_gold: int = 0
    direct_scroll: int = 0

    @property
    def parts(self):
        return tuple(key for key,_ in self.children)

    def descendant(self,path):
        plan=self
        for key in path:
            plan=next((child for part,child in plan.children if part==key),None)
            if plan is None:
                break
        return plan


class ShopModel:
    def __init__(self, data):
        self.data = data
        self.items = data['items']
        self.rules = data['rules']
        self._draw_cache = {}

    def branches(self, item, visited=frozenset()):
        if item in visited:
            return set()
        found = {item}
        for recipe in self.items.get(item, {}).get('recipes', []):
            for part in recipe['parts']:
                found.update(self.branches(part, visited | {item}))
        return found

    def intermediate(self, hero):
        roots = hero['normal'] + hero['antique']
        branches = set().union(*(self.branches(item) for item in roots))
        return sorted(item for item in branches - set(roots) if self.items[item].get('recipes'))

    def price(self, item):
        return self.items.get(item, {}).get('cost', 0)

    def component_plan(self, item, owned, recipe_index=None, *, choices=None):
        if owned is None:
            return None
        return self._planned_missing(item,Counter(owned),expand=True,recipe_index=recipe_index,
                                     choices=choices)

    def shared_parts(self, target, shelf):
        """Prefer the item itself, then the direct recipes of other offers."""
        sources={key:key for key in shelf if key!=target}
        for other in shelf:
            if other==target:
                continue
            for recipe in self.items.get(other,{}).get('recipes',()):
                for part in recipe['parts']:
                    sources.setdefault(part,other)
        return sources

    def _planned_missing(self, item, inventory, ancestors=frozenset(), buy_item=True,
                         *, expand=False, recipe_index=None, choices=None, path=()):
        if inventory[item] > 0:
            inventory[item] -= 1
            return PurchasePlan(())
        product = self.items.get(item, {})
        recipes=product.get('recipes',())
        paths = []
        price = self.price(item)
        if buy_item and price > 0 and not product.get('antique') and not (expand and recipes):
            paths.append((PurchasePlan((price,),basics=(item,)),inventory.copy()))
        for index,recipe in enumerate(recipes):
            if recipe_index is not None and recipe_index!=index:
                continue
            if item in ancestors:
                break
            branch_stock = inventory.copy()
            scroll=recipe['scroll']
            if scroll and branch_stock[recipe['recipe']]>0:
                branch_stock[recipe['recipe']]-=1
                scroll=0
            direct_scroll=scroll
            costs = [scroll] if scroll else []
            children=[]
            basics=[]
            for part in recipe['parts']:
                child_path=path+(part,) if choices else ()
                missing = self._planned_missing(part,branch_stock,ancestors | {item},expand=expand,
                    recipe_index=choices.get(child_path) if choices else None,choices=choices,path=child_path)
                if missing is None:
                    break
                # Preserve the exact stock allocation made by this route. Replanning
                # children independently would count the same owned part twice.
                if missing.costs and expand:
                    children.append((part,missing))
                costs.extend(missing.costs)
                basics.extend(missing.basics)
                scroll+=missing.scroll_gold
            else:
                plan=PurchasePlan(tuple(costs),tuple(children),tuple(basics),index,scroll,direct_scroll)
                paths.append((plan,branch_stock))
        if not paths:
            return None
        plan,remainder=min(paths,key=lambda path:(sum(path[0].costs),len(path[0].costs)))
        inventory.clear()
        inventory.update(remainder)
        return plan

    def _route(self, item, owned, gold, cap, seen, skipped, current, pinned, manual):
        r = self.rules
        record = self.items[item]
        inventory = Counter(owned)
        if inventory[item]:
            return Offer(item, 0, 0, '已持有，本模型排除')
        raw_price = record['cost']
        plan = self._planned_missing(item, inventory, buy_item=not record.get('recipes'))
        if plan is None:
            return Offer(item, 0, raw_price, '配方或价格数据缺失')
        costs=plan.costs
        remaining = sum(costs)
        if item in pinned:
            return Offer(item, 0, remaining, '已固定，下次保留', 1.0)
        if not costs:
            return Offer(item, 0, remaining, '已满足合成材料')
        item_offers = [price for price in costs if price > 0]
        min_price = min(item_offers,default=remaining)
        if min_price > cap:
            return Offer(item, 0, remaining, '最低待购组件超出关卡价格窗口')
        consumed = any(inventory[part] < count for part, count in Counter(owned).items())
        truly_craftable = any(
            not (Counter(recipe['parts']) - Counter(owned))
            for recipe in record.get('recipes', [])
        )
        is_antique = record.get('antique', False)
        weight = r['antique'] if is_antique else 1.0
        notes = []
        if truly_craftable:
            if not record.get('requiresOffer'):
                return Offer(item, 0, remaining, '转入物品栏合成单独入口')
            weight *= r['recipe']
            notes.append('凑齐配件，仍需刷配方')
        elif consumed:
            weight *= 1 + (r['upgrade'] - 1) * (r['antiqueUpgrade'] if is_antique else 1)
            notes.append('已有组件')
        if min_price > gold:
            weight *= r['affordableManual'] if manual else r['affordableAuto']
            notes.append('最低缺件暂买不起')
        if consumed and raw_price > 0 and raw_price < gold * r['lowCostPct'] / 100:
            weight *= r['lowCost']
            notes.append('低价升级路线')
        if item in skipped:
            weight *= r['skipped']
            notes.append('标记跳过')
        elif item in seen or item in current:
            weight *= r['seen']
            notes.append('已出现')
        return Offer(item, weight, remaining, ' · '.join(notes) or '进入估算候选')

    def _marginal(self, offers, slots):
        positive = [offer for offer in offers if offer.weight > 0]
        count = len(positive)
        if not count or slots <= 0:
            return {}
        if slots >= count:
            return {offer.item: 1.0 for offer in positive}
        weights = [offer.weight for offer in positive]
        if slots == 1:
            total = sum(weights)
            return {offer.item: weight/total for offer, weight in zip(positive,weights)}
        if count not in self._draw_cache:
            if len(self._draw_cache) > 3:
                self._draw_cache.clear()
            self._draw_cache[count] = np.random.default_rng(7010).gumbel(size=(8192,count)).astype(np.float32)
        ranking = self._draw_cache[count] + np.asarray([log(w) for w in weights],dtype=np.float32)
        chosen = np.argpartition(ranking, -slots, axis=1)[:, -slots:]
        frequency = np.bincount(chosen.ravel(),minlength=count)/len(chosen)
        return {offer.item: float(prob) for offer, prob in zip(positive,frequency)}

    def regular(self, hero_key, owned, gold, stage, seen, skipped, current, pinned, slots, manual):
        hero = self.data['heroes'][hero_key]
        sections = [(item,'常规') for item in hero['normal']] + [(item,'古董') for item in hero['antique']]
        sections += [(item,'配件路线') for item in self.intermediate(hero)]
        known={item for item,_ in sections}
        sections += [(item,'实见商品') for item in sorted(current - known) if item in self.items]
        missing=[name for required,name in ((owned is None,'背包'),(gold is None,'金币'),
                 (stage not in self.data['stages'],'刚结束的关卡')) if required]
        if missing:
            return [(Offer(item,0,self.price(item),'待确认：'+'、'.join(missing)),kind) for item, kind in sections]
        cap = self.data['stages'][stage]
        rows = [(self._route(item, owned, gold, cap, seen, skipped, current, pinned, manual), kind) for item, kind in sections]
        retained = sum(offer.probability == 1 for offer, _ in rows)
        result = self._marginal([offer for offer, _ in rows], max(0, slots-retained))
        return [(Offer(offer.item, offer.weight, offer.remaining, offer.detail,
                       offer.probability if offer.probability is not None else result.get(offer.item,0)), kind)
                for offer, kind in rows]

    def limited(self, gold, stage):
        r = self.rules
        stage_number = list(self.data['stages']).index(stage) + 1 if stage in self.data['stages'] else None
        rows = []
        for item in self.data['limited']:
            price = self.price(item)
            cost = round(price * (1-r['limitedDiscount']/100))
            enabled = stage_number is not None and (stage_number <= r['lateRound'] or price >= r['lateMin'])
            rows.append(Offer(item,int(enabled),cost,'符合关卡价位' if enabled else '低于后期底价'))
        missing=[name for required,name in ((gold is None,'金币'),(stage_number is None,'刚结束的关卡')) if required]
        if missing:
            return [Offer(row.item,0,row.remaining,'待确认：'+'、'.join(missing)) for row in rows]
        cap = r['limitedGoldPct']/100 * gold
        has_affordable = any(row.weight and row.remaining < cap for row in rows)
        eligible = {row.item for row in rows if row.weight and (not has_affordable or row.remaining < cap)}
        return [
            Offer(row.item,int(row.item in eligible),row.remaining,
                  '普通装备分支内均匀估算' if row.item in eligible else '价位过滤',
                  int(row.item in eligible)/len(eligible) if eligible else None)
            for row in rows
        ]

