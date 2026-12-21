from badata.i18n.i18n import tr


class ComparisonEntries:
    """comparison / entries behavior for CompareDialog."""

    def _make_entry(self, record, options=None):
        """把原始记录包装成带唯一 key 与配置选项的对比项。"""
        entry = dict(record)
        self._entry_seq += 1
        entry["__key"] = self._entry_seq
        if options is not None:
            entry["__options"] = list(options)
        elif self.data_key == "Units" and self.dm is not None:
            entry["__options"] = self._current_unit_options(record.get("Id"))
        else:
            entry["__options"] = None
        return entry

    def _current_unit_options(self, unit_id):
        """单位当前的配置：优先取详情页设定，否则取默认配置。"""
        if self.dm is None:
            return []
        state = self.dm.get_unit_option_state(unit_id)
        if state is not None:
            return list(state)
        return list(self.dm.get_default_unit_options(unit_id))

    @staticmethod
    def _entry_key(item):
        key = item.get("__key")
        return key if key is not None else item.get("Id")

    def _entry_options(self, item):
        """返回该对比项使用的配置选项；非单位返回 None。"""
        options = item.get("__options")
        if options is not None:
            return options
        if self.data_key == "Units" and self.dm is not None:
            return self._current_unit_options(item.get("Id"))
        return None

    @staticmethod
    def _options_signature(options):
        if options is None:
            return None
        return tuple(sorted(o.get("Id") for o in options if o is not None))

    def _comparison_unit(self, item):
        if self.data_key != "Units":
            return None
        return self.dm.get_effective_unit(item) if self.dm is not None else item

    def _comparison_artwork(self, item):
        if self.data_key == 'Units':
            return 'unit', self._comparison_unit(item)
        return {'Weapons': 'weapon', 'Ammunitions': 'ammo'}.get(self.data_key), item

    def _entry_config_label(self, entry):
        if self.data_key != "Units":
            return ""
        names = [option.get("Name") or f"#{option['Id']}" for option in self._entry_options(entry) or ()]
        return " / ".join(names) or tr("无改装")

    def _refresh_entry_labels(self):
        """Use the same name, including the current configuration, in matrices and charts."""
        names = []
        for item in self.items:
            record = self._comparison_unit(item) or item
            name = record.get("HUDName") or record.get("Name") or f"ID:{item.get('Id')}"
            config = self._entry_config_label(item)
            names.append(f"{name} · {config}" if config else name)
        duplicates = {name for name in names if names.count(name) > 1}
        for item, name in zip(self.items, names):
            item["__display"] = f"{name} #{self._entry_key(item)}" if name in duplicates else name
