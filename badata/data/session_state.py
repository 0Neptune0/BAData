"""Mutable per-manager state; source switches reset only table-dependent values."""
from badata.i18n.i18n import tr
from badata.data.session_storage import load_blacklist, save_blacklist


class DataSession:
    """Keep legacy attributes writable, including on partially initialized managers."""

    def _init_session(self, state_dir, default_target):
        self.dps_target = default_target
        self.unit_option_states = {}
        self.blacklist_callbacks = []
        self.blacklist_file = state_dir / "ammo_blacklist.json"
        self.AMMO_BLACKLIST = self._load_blacklist()

    def _reset_source_state(self):
        self.unit_option_states.clear()
        self._default_option_cache = {}
        self._options_by_modification = None
        self._modifications_by_unit = None

    def set_unit_option_state(self, unit_id, option_list):
        self.unit_option_states[unit_id] = option_list

    def get_unit_option_state(self, unit_id):
        return self.unit_option_states.get(unit_id)

    # ---------- 弹药黑名单 ----------
    def is_ammo_blacklisted(self, ammo_id):
        return ammo_id in self.AMMO_BLACKLIST

    def toggle_ammo_blacklist(self, ammo_id):
        """返回 True 表示加入黑名单，False 表示移除"""
        if ammo_id in self.AMMO_BLACKLIST:
            self.AMMO_BLACKLIST.remove(ammo_id)
            self._save_blacklist()
            return False
        else:
            self.AMMO_BLACKLIST.append(ammo_id)
            self._save_blacklist()
            return True

    def register_blacklist_callback(self, callback):
        self.blacklist_callbacks.append(callback)

    def notify_blacklist_changed(self):
        for callback in tuple(self.blacklist_callbacks):
            try:
                callback()
            except Exception as e:
                print(f"{tr('刷新黑名单关联视图失败: ')}{e}")

    def _load_blacklist(self):
        return load_blacklist(self.blacklist_file)

    def _save_blacklist(self):
        save_blacklist(self.blacklist_file, self.AMMO_BLACKLIST)
