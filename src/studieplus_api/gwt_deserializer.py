"""
GWT-RPC Response Deserializer for StudiePlus

Stack-based deserializer that mirrors the JavaScript implementation.
See CLAUDE.md for detailed documentation of the format.
"""

import html
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

AFLEVERING_STATUS_NAMES = {
    0: 'Åben',
    1: 'Låst',
    2: 'Rettet',
    3: 'Afvist',
    4: 'Afvist og rettet',
}

_CONCAT_OPEN = ".concat("
_CONCAT_CLOSE = ")"


def decode_gwt_payload(content: str) -> list:
    """
    Decode the payload after the //OK or //EX prefix into one flat list.

    For protocol versions below 8 the JS client evaluates the payload with
    eval(). Large responses are emitted by the server as
    [chunk1].concat([chunk2]).concat(...), so eval yields the chunks joined
    into one array. Each chunk is decoded as JSON and joined the same way.
    """
    decoder = json.JSONDecoder()
    content = content.strip()
    result, pos = decoder.raw_decode(content)
    while pos < len(content):
        if not content.startswith(_CONCAT_OPEN, pos):
            raise ValueError(f"Unexpected data in GWT payload at position {pos}")
        chunk, pos = decoder.raw_decode(content, pos + len(_CONCAT_OPEN))
        if not content.startswith(_CONCAT_CLOSE, pos):
            raise ValueError(f"Unterminated .concat( in GWT payload at position {pos}")
        pos += len(_CONCAT_CLOSE)
        result = result + chunk
    return result


@dataclass
class SkemaLesson:
    """Parsed lesson from GWT response."""
    lesson_id: int = 0
    subject: str = ""
    class_name: str = ""  # Class name from aktivitet_list (e.g., "htxqr24")
    teachers: List[str] = field(default_factory=list)
    rooms: List[str] = field(default_factory=list)
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    note: str = ""
    homework: str = ""  # Homework text (from SkemaNote2 containing "Lektier")
    has_homework: bool = False
    has_note: bool = False
    has_files: bool = False
    file_container_id: int = 0

    def __repr__(self):
        time_str = ""
        if self.start_time and self.end_time:
            time_str = f"{self.start_time.strftime('%Y-%m-%d %H:%M')}-{self.end_time.strftime('%H:%M')}"
        teachers = ", ".join(self.teachers) if self.teachers else "?"
        rooms = ", ".join(self.rooms) if self.rooms else "?"
        return f"Lesson({self.subject} {time_str} | {teachers} @ {rooms})"


class GWTDeserializer:
    """
    Stack-based GWT-RPC deserializer.

    Mirrors the JavaScript implementation:
    - a.b = data array
    - a.a = stack pointer (decrements on read)
    - a.d = string table (1-based indexing)
    - a.e = object cache (for back-references)
    """

    def __init__(self, response: str):
        self.raw = response
        self.data: List[Any] = []       # a.b in JS
        self.pos: int = 0               # a.a in JS (stack pointer)
        self.strings: List[str] = []    # a.d in JS
        self.objects: List[Any] = []    # a.e in JS (object cache)

        self._deserializers: Dict[str, Callable] = {}
        self._register_deserializers()
        self._parse_response()

    def _register_deserializers(self):
        """Register deserializers for known class types."""
        self._deserializers = {
            # Java standard types
            'java.util.ArrayList': self._deserialize_arraylist,
            'java.util.HashMap': self._deserialize_hashmap,
            'java.lang.Integer': self._deserialize_integer,
            'java.lang.Boolean': self._deserialize_boolean_obj,

            # GWT types
            'dk.uddata.gwt.comm.shared.UDate': self._deserialize_udate,

            # Main data types
            'dk.uddata.model.skema.PersSkemaData': self._deserialize_pers_skema_data,
            'dk.uddata.model.skema.SkemaBegivenhed': self._deserialize_skema_begivenhed,
            'dk.uddata.model.skema.SkemaBegivenhed$LokalerISkema': self._deserialize_lokaler,
            'dk.uddata.model.skema.SkemaBegivenhed$MedarbejderISkema': self._deserialize_medarbejder,
            'dk.uddata.model.skema.SkemaBegivenhed$AktiviteterISkema': self._deserialize_aktiviteter,
            'dk.uddata.model.skema.SkemaBegivenhed$ElevISkema': self._deserialize_elev_i_skema,
            'dk.uddata.model.skema.SkemaBegivenhed$FagISkema': self._deserialize_fag_i_skema,
            'dk.uddata.model.skema.SkemaBegivenhed$Status': self._deserialize_enum,
            'dk.uddata.model.skemanoter.SkemaNote2': self._deserialize_skema_note,
            'dk.uddata.model.skemanoter.Note': self._deserialize_note,

            # Aarstyp types (Jcg: a=AarsagsType, b=obj, c=int, d=AmuKode, e=string, f=bool, g=Status)
            'dk.uddata.model.skema.Aarstyp': self._deserialize_aarstyp,
            'dk.uddata.model.skema.Aarstyp$AarsagsType': self._deserialize_enum,
            'dk.uddata.model.skema.Aarstyp$AmuKode': self._deserialize_enum,
            'dk.uddata.model.skema.Aarstyp$Status': self._deserialize_enum,

            # Frareg types
            'dk.uddata.model.skema.Frareg': self._deserialize_frareg,
            'dk.uddata.model.skema.Frareg$Status': self._deserialize_enum,

            # Frava types (present only in weeks with fravær registrations)
            'dk.uddata.model.skema.Frava': self._deserialize_frava,
            'dk.uddata.model.skema.Frava$Status': self._deserialize_enum,

            # Fraver types (absence — present only in weeks with registered fravær)
            'dk.uddata.model.skema.Fraver': self._deserialize_fraver,
            'dk.uddata.model.skema.Fraver$Status': self._deserialize_enum,

            # Fravk types
            'dk.uddata.model.skema.Fravk': self._deserialize_fravk,
            'dk.uddata.model.skema.Fravk$FravkStatus': self._deserialize_enum,

            # Other types
            'dk.uddata.model.bruger.Skemaelev': self._deserialize_skemaelev,
            'dk.uddata.model.skema.SkemaUvfo': self._deserialize_skema_uvfo,
            'dk.uddata.model.skema.SkemaTools$FravaStatus': self._deserialize_enum,
            'dk.uddata.model.skema.SkemaTools$RegModel': self._deserialize_enum,
            'dk.uddata.model.skema.SkemaTools$RegStatus': self._deserialize_enum,

            # Assignment types (Opgaver)
            'dk.uddata.model.opgave.Aflevering': self._deserialize_aflevering,
            'dk.uddata.model.opgave.OpgaveElev': self._deserialize_opgave_elev,
            'dk.uddata.model.opgave.AfleveringBedoemmelse': self._deserialize_aflevering_bedoemmelse,
            'dk.uddata.model.opgave.AfleveringStatus': self._deserialize_enum,
            'dk.uddata.model.opgave.BedoemmelsesForm': self._deserialize_enum,

            # User types needed for assignments
            'dk.uddata.model.bruger.Medarbejder': self._deserialize_bruger_medarbejder,
            'dk.uddata.model.bruger.Elev': self._deserialize_bruger_elev,
            'dk.uddata.gwt.comm.shared.user.RolleType': self._deserialize_enum,

            # Other assignment-related types
            'dk.uddata.model.undervisningsplan.UndervisningsforloebResume': self._deserialize_undervisningsforloeb_resume,
        }

    def _parse_response(self):
        """Parse GWT response into data array and string table."""
        content = self.raw.strip()

        if content.startswith("//OK"):
            content = content[4:]
        elif content.startswith("//EX"):
            raise ValueError(f"GWT Exception: {content}")

        parsed = decode_gwt_payload(content)

        # GWT-RPC format: [data..., ["strings"], flags, version]
        # String table is at index -3, flags at -2, version at -1
        if len(parsed) < 3:
            raise ValueError("Response too short")

        if not isinstance(parsed[-3], list):
            raise ValueError("Could not find string table at expected position")

        self.strings = parsed[-3]
        # Data is everything before string table
        self.data = parsed[:-3]
        # Stack pointer starts at end of data (read backwards)
        self.pos = len(self.data)

    def _pop(self) -> Any:
        """Pop a value from the stack (a.b[--a.a] in JS)."""
        self.pos -= 1
        if self.pos < 0:
            raise ValueError("Stack underflow")
        return self.data[self.pos]

    def _peek(self, offset: int = 0) -> Any:
        """Peek at a value without popping."""
        idx = self.pos - 1 - offset
        if idx < 0:
            return None
        return self.data[idx]

    def _read_string(self) -> Optional[str]:
        """
        Read a string using pqd pattern (SINGLE pop):
        val = a.b[--a.a]; return val > 0 ? a.d[val - 1] : null

        Note: The babel-inlined JS had a bug that looked like TWO pops,
        but the original source_clean.js shows it's a SINGLE pop.
        """
        val = self._pop()
        # Ensure val is an integer for indexing
        if isinstance(val, float):
            val = int(val)
        if isinstance(val, int) and val > 0 and val <= len(self.strings):
            return self.strings[val - 1]
        return None

    def _read_bool(self) -> bool:
        """Read a boolean (!!a.b[--a.a] in JS)."""
        return bool(self._pop())

    def _is_class_marker(self, s: str) -> bool:
        """Check if a string is a GWT class marker (package.Class/hash)."""
        if '/' not in s:
            return False
        # Class markers have format: dk.uddata.model.skema.ClassName/123456
        parts = s.split('/')
        if len(parts) != 2:
            return False
        # Class part should have dots (package structure)
        class_part = parts[0]
        if '.' not in class_part:
            return False
        # Hash part should be numeric
        try:
            int(parts[1])
            return True
        except ValueError:
            return False

    def _read_object(self) -> Any:
        """
        Read an object using iqd pattern.

        b = a.b[--a.a]
        if (b < 0) return a.e[-(b + 1)]  // back-reference
        c = b > 0 ? a.d[b - 1] : null    // class string
        if (c == null) return null
        // deserialize and cache
        """
        b = self._pop()

        # Ensure b is an integer for comparisons and indexing
        if isinstance(b, float):
            b = int(b)

        if not isinstance(b, int):
            return None

        if b < 0:
            # Back-reference to previously deserialized object
            idx = -(b + 1)
            if 0 <= idx < len(self.objects):
                return self.objects[idx]
            return None

        if b == 0:
            return None

        # Get class string from string table (1-based)
        if b > len(self.strings):
            return None
        class_str = self.strings[b - 1]

        # Only treat as class marker if it has proper format (package.Class/hash)
        if not self._is_class_marker(class_str):
            # Not a class marker - this is unexpected, return raw value
            return b

        # Exact class-name match: a prefix match would let e.g.
        # SkemaBegivenhed$ElevISkema fall through to the SkemaBegivenhed deserializer.
        class_name = class_str.rsplit('/', 1)[0]
        deserializer = self._deserializers.get(class_name)

        if deserializer is None:
            # Unknown type - create placeholder and skip
            obj = {'_class': class_str, '_unknown': True}
            self.objects.append(obj)
            return obj

        # Reserve slot in object cache before deserializing
        obj_idx = len(self.objects)
        self.objects.append(None)

        # Deserialize
        try:
            obj = deserializer()
        except Exception as e:
            obj = {'_class': class_str, '_error': str(e)}
        self.objects[obj_idx] = obj

        return obj

    def _deserialize_arraylist(self) -> List[Any]:
        """
        Deserialize ArrayList (Fod function).

        e = a.b[--a.a]  // count
        for (c = 0; c < e; ++c) {
            d = iqd(a)  // read element
            list.add(d)
        }
        """
        count = self._pop()
        result = []
        for _ in range(count):
            item = self._read_object()
            result.append(item)
        return result

    def _deserialize_hashmap(self) -> dict:
        """Deserialize HashMap - just read count and key/value pairs."""
        count = self._pop()
        result = {}
        for i in range(count):
            key = self._read_object()
            value = self._read_object()
            if key is not None:
                result[str(key)] = value
        return result

    def _deserialize_integer(self) -> int:
        """Deserialize Integer wrapper."""
        return self._pop()

    def _deserialize_boolean_obj(self) -> bool:
        """Deserialize Boolean wrapper."""
        return self._read_bool()

    def _deserialize_pers_skema_data(self) -> dict:
        """
        Deserialize PersSkemaData (Wig function in current skema JS).

        Top-level response object. 22 fields total. The fields we need:
        - b.A: HashMap {UDate -> ArrayList<SkemaBegivenhed>} — lessons by date
        - b.B: HashMap {lesson_id_str -> SkemaNote2} — notes by lesson id
        """
        a = self._read_object()       # 1.  HashMap of Aarstyp
        b = self._read_object()       # 2.  UDate
        c = self._read_object()       # 3.  HashMap
        d = self._read_object()       # 4.  ArrayList (legacy lessons)
        e = self._read_object()       # 5.  HashMap of Frareg
        f = self._read_object()       # 6.  HashMap
        g = self._read_object()       # 7.  HashMap
        i = self._read_object()       # 8.  HashMap of Fravk
        j = self._pop()               # 9.  int
        k = self._pop()               # 10. int
        n = self._pop()               # 11. int
        o = self._pop()               # 12. int
        p = self._pop()               # 13. int
        q = self._read_object()       # 14. type 102
        r = self._read_bool()         # 15. bool
        s = self._pop()               # 16. int
        t = self._pop()               # 17. int
        u = self._read_object()       # 18. UDate
        v = self._read_object()       # 19. HashMap of Skemaelev
        w = self._read_object()       # 20. ArrayList of SkemaUvfo
        A = self._read_object()       # 21. HashMap {date -> [SkemaBegivenhed]}
        B = self._read_object()       # 22. HashMap {lesson_id -> SkemaNote2}

        lessons = []
        if isinstance(A, dict):
            for date_lessons in A.values():
                if isinstance(date_lessons, list):
                    lessons.extend(date_lessons)
        if not lessons and isinstance(d, list):
            lessons = d

        notes_by_lesson = B if isinstance(B, dict) else {}

        return {
            '_class': 'PersSkemaData',
            'lessons': lessons,
            'notes_by_lesson': notes_by_lesson,
        }

    def _deserialize_aktiviteter(self) -> dict:
        """
        Deserialize AktiviteterISkema (aqg function).

        Has 5 fields (NOT 3!):
        b.a = a.b[--a.a]  // int
        b.b = a.b[--a.a]  // int
        b.c = pqd         // string (e.g. "HOLD")
        b.d = pqd         // string (e.g. "htxr24")
        b.e = a.b[--a.a]  // int
        """
        a = self._pop()  # int
        b = self._pop()  # int
        c = self._read_string()  # string (HOLD)
        d = self._read_string()  # string (hold code)
        e = self._pop()  # int
        return {'a': a, 'b': b, 'c': c, 'd': d, 'e': e}

    def _deserialize_elev_i_skema(self) -> dict:
        """
        Deserialize ElevISkema (wrg function in current skema JS).
        Present only in some weeks (e.g. events with individually listed students).

        b.a = Cqd(a, a.b[--a.a])  // string
        b.b = Cqd(a, a.b[--a.a])  // string
        b.c = a.b[--a.a]         // int
        b.d = Cqd(a, a.b[--a.a])  // string
        """
        a = self._read_string()
        b = self._read_string()
        c = self._pop()
        d = self._read_string()
        return {'a': a, 'b': b, 'c': c, 'd': d}

    def _deserialize_fag_i_skema(self) -> dict:
        """
        Deserialize FagISkema (Grg function in current skema JS).

        b.a = a.b[--a.a]         // int
        b.b = Cqd(a, a.b[--a.a])  // string
        """
        a = self._pop()
        b = self._read_string()
        return {'a': a, 'b': b}

    def _deserialize_enum(self) -> dict:
        """
        Deserialize enum types.

        In GWT, the enum factory function reads an ordinal value:
        function m4f(a) {
            var b = a.b[--a.a];  // read ordinal
            return enum_values[b];
        }
        The deserializer function is empty - no additional fields.
        """
        ordinal = self._pop()  # Read the ordinal value
        return {'_class': 'enum', 'ordinal': ordinal}

    def _deserialize_skema_note(self) -> dict:
        """
        Deserialize SkemaNote2 (JFg function in current skema JS).

        Fields (17 total — b.a was added in front, shifting the rest one letter):
        b.a = object (type 25 = Integer)
        b.b = int
        b.c = string
        b.d = int
        b.e = boolean
        b.f = string (homework HTML)
        b.g = string (homework plain text)
        b.i = string (note HTML)
        b.j = string (note plain text)
        b.k = object (type 25 = Integer)
        b.n = string
        b.o = object (type 25 = Integer) — file container id
        b.p = object (type 7 = UDate)
        b.q = object (type 25 = Integer)
        b.r = int
        b.s = int
        b.t = string
        """
        a = self._read_object()   # object (type 25 = Integer)
        b = self._pop()           # int
        c = self._read_string()   # string
        d = self._pop()           # int
        e = self._read_bool()     # boolean
        f = self._read_string()   # string - homework HTML
        g = self._read_string()   # string - homework plain text
        i = self._read_string()   # string - note HTML
        j = self._read_string()   # string - note plain text
        k = self._read_object()   # object (type 25 = Integer)
        n = self._read_string()   # string
        o = self._read_object()   # object (type 25 = Integer)
        p = self._read_object()   # object (type 7 = UDate)
        q = self._read_object()   # object (type 25 = Integer)
        r = self._pop()           # int
        s = self._pop()           # int
        t = self._read_string()   # string

        # o is an Integer object — extract raw int value
        file_container_id = o if isinstance(o, int) else (o.get('value') if isinstance(o, dict) else None)

        return {
            '_class': 'SkemaNote2',
            'id': b,
            'class_name': c,
            'container_id': d,
            'has_files': e,
            'homework_html': f,
            'homework_text': g,
            'note_html': i,
            'note_text': j,
            'date': p,
            'file_container_id': file_container_id,
        }

    def _deserialize_note(self) -> dict:
        """
        Deserialize Note (Lzg function - line 26658).

        b.a = zUb(iqd(a), 24)   // object (Integer/SkemaObjekt)
        b.b = zUb(iqd(a), 169)  // object (Medarbejder/Bruger)
        b.c = zUb(iqd(a), 211)  // object (SkemaNote2)
        """
        a = self._read_object()  # Integer/SkemaObjekt
        b = self._read_object()  # Medarbejder/Bruger
        c = self._read_object()  # SkemaNote2
        return {
            '_class': 'Note',
            'skema_objekt': a,
            'bruger': b,
            'skema_note2': c,
        }

    def _deserialize_aarstyp(self) -> dict:
        """
        Deserialize Aarstyp (Jcg function in current skema JS).
        b.a = cVb(Tud(a), 437)  // AarsagsType
        b.b = cVb(Tud(a), 26)   // object
        b.c = a.b[--a.a]        // int
        b.d = cVb(Tud(a), 566)  // AmuKode
        b.e = string reader     // string
        b.f = avd(a)            // boolean (added Dec 2026)
        b.g = cVb(Tud(a), 333)  // Status
        """
        a = self._read_object()  # AarsagsType
        b = self._read_object()  # object
        c = self._pop()          # int
        d = self._read_object()  # AmuKode
        e = self._read_string()  # string
        f = self._read_bool()    # boolean
        g = self._read_object()  # Status
        return {'_class': 'Aarstyp'}

    def _deserialize_frareg(self) -> dict:
        """
        Deserialize Frareg (ceg function).
        b.a = a.b[--a.a]        // int
        b.b = a.b[--a.a]        // int
        b.c = a.b[--a.a]        // int
        b.d = zUb(iqd(a), 312)  // Frareg$Status
        """
        a = self._pop()          # int
        b = self._pop()          # int
        c = self._pop()          # int
        d = self._read_object()  # Status
        return {'_class': 'Frareg'}

    def _deserialize_frava(self) -> dict:
        """
        Deserialize Frava (Ehg function).
        b.? = IUb(Gqd(a),25)   // object
        b.? = a.b[--a.a]       // int
        b.? = IUb(Gqd(a),25)   // object
        b.? = IUb(Gqd(a),7)    // object (UDate)
        b.? = Nqd(a, pop)      // string
        b.? = Nqd(a, pop)      // string
        b.? = IUb(Gqd(a),7)    // object (UDate)
        b.? = IUb(Gqd(a),7)    // object (UDate)
        b.? = IUb(Gqd(a),238)  // object (Frava$Status)
        b.? = Nqd(a, pop)      // string
        """
        self._read_object()  # object
        self._pop()          # int
        self._read_object()  # object
        self._read_object()  # UDate
        self._read_string()  # string
        self._read_string()  # string
        self._read_object()  # UDate
        self._read_object()  # UDate
        self._read_object()  # Frava$Status
        self._read_string()  # string
        return {'_class': 'Frava'}

    def _deserialize_fraver(self) -> dict:
        """
        Deserialize Fraver (bdg function — absence registration).
        b.? = CUb(jqd(a),7)    // object (UDate)
        b.? = a.b[--a.a]       // int
        b.? = a.b[--a.a]       // int
        b.? = CUb(jqd(a),25)   // object
        b.? = CUb(jqd(a),25)   // object
        b.? = a.b[--a.a]       // int
        b.? = qqd(a, pop)      // string
        b.? = qqd(a, pop)      // string
        b.? = a.b[--a.a]       // int
        b.? = CUb(jqd(a),225)  // object (Fraver$Status)
        """
        self._read_object()  # UDate
        self._pop()          # int
        self._pop()          # int
        self._read_object()  # object
        self._read_object()  # object
        self._pop()          # int
        self._read_string()  # string
        self._read_string()  # string
        self._pop()          # int
        self._read_object()  # Fraver$Status
        return {'_class': 'Fraver'}

    def _deserialize_fravk(self) -> dict:
        """
        Deserialize Fravk (ugg function).
        b.a = pqd_pattern       // string
        b.b = pqd_pattern       // string
        b.c = pqd_pattern       // string
        b.d = zUb(iqd(a), 521)  // FravkStatus
        b.e = zUb(iqd(a), 24)   // object
        """
        a = self._read_string()  # string
        b = self._read_string()  # string
        c = self._read_string()  # string
        d = self._read_object()  # FravkStatus
        e = self._read_object()  # object
        return {'_class': 'Fravk'}

    def _deserialize_skemaelev(self) -> dict:
        """
        Deserialize Skemaelev (XGf function).
        b.a = BUb(iqd(a))       // boolean object
        b.b = BUb(iqd(a))       // boolean object
        b.c = zUb(iqd(a), 24)   // object
        b.d = pqd_pattern       // string
        b.e = zUb(iqd(a), 24)   // object
        b.f = pqd_pattern       // string
        b.g = zUb(iqd(a), 24)   // object
        b.i = pqd_pattern       // string
        b.pb = pqd_pattern      // string
        """
        a = self._read_object()  # boolean obj
        b = self._read_object()  # boolean obj
        c = self._read_object()  # object
        d = self._read_string()  # string
        e = self._read_object()  # object
        f = self._read_string()  # string
        g = self._read_object()  # object
        i = self._read_string()  # string
        pb = self._read_string() # string
        return {'_class': 'Skemaelev', 'name': f}

    def _deserialize_skema_uvfo(self) -> dict:
        """
        Deserialize SkemaUvfo (Wtg function).
        b.a = a.b[--a.a]        // int
        b.b = zUb(iqd(a), 7)    // UDate
        b.c = zUb(iqd(a), 7)    // UDate
        b.d = pqd_pattern       // string
        b.e = a.b[--a.a]        // int
        b.f = zUb(iqd(a), 7)    // UDate
        b.g = pqd_pattern       // string
        a.b[--a.a]              // skip
        b.i = a.b[--a.a]        // int
        b.j = a.b[--a.a]        // int
        b.k = a.b[--a.a]        // int
        b.n = zUb(iqd(a), 7)    // UDate
        b.o = zUb(iqd(a), 7)    // UDate
        """
        a = self._pop()          # int
        b = self._read_object()  # UDate
        c = self._read_object()  # UDate
        d = self._read_string()  # string
        e = self._pop()          # int
        f = self._read_object()  # UDate
        g = self._read_string()  # string
        self._pop()              # skip
        i = self._pop()          # int
        j = self._pop()          # int
        k = self._pop()          # int
        n = self._read_object()  # UDate
        o = self._read_object()  # UDate
        return {'_class': 'SkemaUvfo', 'name': d}

    def _deserialize_udate(self) -> Optional[datetime]:
        """
        Deserialize UDate (DKd function).

        Structure: [sec, min, hour, day, month, year, "UDate:"_idx, class_marker]
        The class marker is already consumed by _read_object.
        The "UDate:" marker is a SINGLE pop (not double like old buggy pqd).
        """
        # Read "UDate:" marker string (single pop - it's a string index)
        self._pop()  # discard "UDate:" marker (we don't need the string itself)

        year = self._pop()
        month = self._pop()
        day = self._pop()
        hour = self._pop()
        minute = self._pop()
        second = self._pop()

        try:
            return datetime(year + 1900, month + 1, day, hour, minute, second)
        except (ValueError, TypeError):
            return None

    def _deserialize_lokaler(self) -> dict:
        """
        Deserialize LokalerISkema (org function).

        b.a = a.b[--a.a]           // lokale_id
        b.b = pqd_pattern          // lokale navn
        b.c = a.b[--a.a]           // int
        """
        lokale_id = self._pop()
        lokale_navn = self._read_string()
        c = self._pop()

        return {
            'id': lokale_id,
            'navn': lokale_navn,
            'c': c
        }

    def _deserialize_medarbejder(self) -> dict:
        """
        Deserialize MedarbejderISkema (xrg function).

        b.a = a.b[--a.a]           // medarbejder_id
        b.b = pqd_pattern          // initialer/navn
        b.c = a.b[--a.a]           // int
        b.d = zUb(iqd(a), 24)      // nested object
        """
        medarbejder_id = self._pop()
        navn = self._read_string()
        c = self._pop()
        d = self._read_object()

        return {
            'id': medarbejder_id,
            'navn': navn,
            'c': c,
            'd': d
        }

    def _deserialize_skema_begivenhed(self) -> SkemaLesson:
        """
        Deserialize SkemaBegivenhed (_vg function in current skema JS).

        42 fields read in order (b.a-b.d were added in front of the former 38).
        We only extract the fields we care about.
        """
        lesson = SkemaLesson()

        # b.a = ? (type 25)
        a = self._read_object()

        # b.b = ? (string)
        b = self._read_string()

        # b.c = ? (type 7 = UDate)
        c = self._read_object()

        # b.d = ? (type 217)
        d = self._read_object()

        # b.e = aktivitetList (ArrayList) - contains class info
        aktivitet_list = self._read_object()

        # Extract class_name from aktivitet_list
        if isinstance(aktivitet_list, list):
            for akt in aktivitet_list:
                if isinstance(akt, dict) and akt.get('d'):
                    lesson.class_name = akt['d']
                    break

        # b.g = bemerkning (string)
        bemerkning = self._read_string()

        # b.i = ? (string)
        i = self._read_string()

        # b.j = ? (boolean)
        j = self._read_bool()

        # b.k = ? (int)
        k = self._pop()

        # b.n = ? (type 25)
        n = self._read_object()

        # b.o = ? (ArrayList)
        o = self._read_object()

        # b.p = ? (int)
        p = self._pop()

        # b.q = ? (type 25)
        q = self._read_object()

        # b.r = ? (boolean)
        r = self._read_bool()

        # b.s = ? (ArrayList)
        s = self._read_object()

        # b.t = ? (type 407)
        t = self._read_object()

        # b.u = ? (int)
        u = self._pop()

        # b.v = ? (type 249)
        v = self._read_object()

        # b.w = ? (int)
        w = self._pop()

        # b.A = skoleFag (string) - SUBJECT (found by JS debugging!)
        skolefag = self._read_string()
        if skolefag:
            lesson.subject = skolefag

        # b.B = ? (boolean)
        B = self._read_bool()

        # b.D = ? (int)
        D = self._pop()

        # b.F = lokaleList (ArrayList) - ROOMS
        lokale_list = self._read_object()
        if isinstance(lokale_list, list):
            for lok in lokale_list:
                if isinstance(lok, dict) and lok.get('navn'):
                    lesson.rooms.append(lok['navn'])

        # b.G = ? (boolean)
        G = self._read_bool()

        # b.H = medarbejderList (ArrayList) - TEACHERS
        medarbejder_list = self._read_object()
        if isinstance(medarbejder_list, list):
            for med in medarbejder_list:
                if isinstance(med, dict) and med.get('navn'):
                    lesson.teachers.append(med['navn'])

        # b.I = ? (boolean)
        I = self._read_bool()

        # b.J = ? (string)
        J = self._read_string()

        # b.K = objekt_id (type 25)
        K = self._read_object()

        # b.L = ? (string)
        L = self._read_string()

        # b.M = ? (boolean)
        M = self._read_bool()

        # b.N = planlegger (string)
        N = self._read_string()

        # b.O = ? (boolean)
        O = self._read_bool()

        # b.P = ? (type 620)
        P = self._read_object()

        # b.Q = ? (type 210)
        Q = self._read_object()

        # b.R = skema_id (Integer type 25) - THIS IS THE LESSON ID!
        R = self._read_object()
        if isinstance(R, int):
            lesson.lesson_id = R

        # b.S = ? (type 25)
        S = self._read_object()

        # b.T = ? (string) - Note: Subject is actually in b.A, not here
        T = self._read_string()

        # b.U = slut (UDate) - END TIME
        slut = self._read_object()
        if isinstance(slut, datetime):
            lesson.end_time = slut

        # b.V = start (UDate) - START TIME
        start = self._read_object()
        if isinstance(start, datetime):
            lesson.start_time = start

        # b.W = Status (SkemaBegivenhed$Status enum — sync status, not cancellation)
        W = self._read_object()

        # b.X = ? (int)
        X = self._pop()

        # b.Z = ? (boolean)
        Z = self._read_bool()

        # Note from bemerkning
        if bemerkning:
            lesson.note = bemerkning

        return lesson

    # ==================== ASSIGNMENT DESERIALIZERS ====================

    def _deserialize_aflevering(self) -> dict:
        """
        Deserialize Aflevering (Ked function in fresh assignment JS).

        13 fields (updated from fresh JS source 2026-03-13):
        b.a = Gic(a), type 10   = UDate (submission datetime)
        b.b = Gic(a), type 239  = AfleveringBedoemmelse
        b.c = Gic(a), type 22   = ArrayList
        b.d = a.b[--a.a]        = int (container_id)
        b.e = Gic(a), type 149  = Elev
        b.f = Gic(a), type 212  = object
        b.g = Pic(a)            = boolean
        b.i = Pic(a)            = boolean
        b.j = Gic(a), type 43   = Long/Integer
        b.k = Gic(a), type 213  = OpgaveElev
        b.n = Gic(a), type 182  = AfleveringStatus
        b.o = Pic(a)            = boolean
        b.p = Gic(a), type 22   = ArrayList (NEW)
        """
        a = self._read_object()      # UDate = submission datetime
        b = self._read_object()      # AfleveringBedoemmelse
        c = self._read_object()      # ArrayList
        d = self._pop()              # int = container_id
        e = self._read_object()      # Elev
        f = self._read_object()      # object
        g = self._read_bool()        # boolean
        i = self._read_bool()        # boolean
        j = self._read_object()      # Long/Integer
        k = self._read_object()      # OpgaveElev
        n = self._read_object()      # AfleveringStatus
        o = self._read_bool()        # boolean
        p = self._read_object()      # ArrayList (NEW)

        return {
            '_class': 'Aflevering',
            'opgave_elev': k,
            'submission_date': a,
            'submitted': a is not None and isinstance(a, datetime),
            'status': n,
            'bedoemmelse': b,
            'container_id': d,
        }

    def _deserialize_opgave_elev(self) -> dict:
        """
        Deserialize OpgaveElev (ehd function - line 41046 in assignment_source_clean.js).

        This contains the actual assignment information we need:
        - subject (b.A)
        - title (b.v)
        - student_time (b.n)
        - subject_total_hours (b.o)
        - week (b.r)
        - deadline (b.D)
        - start_date (b.C)

        Fields read in order:
        hhd(b, Fic(a), 10)    -> b.f = object
        ihd(b, pop)           -> b.g = int
        jhd(b, Mic(a, pop))   -> b.i = string
        khd(b, Fic(a), 120)   -> b.j = object
        lhd(b, Mic(a, pop))   -> b.k = string
        mhd(b, Pic(a))        -> b.n = float (STUDENT TIME, shown as Fordybelsestid)
        nhd(b, Pic(a))        -> b.o = float (Fordybelsestid summed over the subject)
        ohd(b, Fic(a), 10)    -> b.p = object
        phd(b, Fic(a), 10)    -> b.q = object
        qhd(b, pop)           -> b.r = int (WEEK)
        rhd(b, Fic(a), 112)   -> b.s = object
        shd(b, pop)           -> b.t = int
        thd(b, pop)           -> b.u = int
        uhd(b, Mic(a, pop))   -> b.v = string (TITLE)
        vhd(b, Oic(a))        -> b.w = boolean
        whd(b, Mic(a, pop))   -> b.A = string (SUBJECT)
        xhd(b, Fic(a), 130)   -> b.B = object
        yhd(b, Fic(a), 43)    -> b.C = object (START DATE)
        zhd(b, Fic(a), 43)    -> b.D = object (DEADLINE)
        Ahd(b, Oic(a))        -> b.F = boolean
        """
        f = self._read_object()      # type 10
        g = self._pop()              # int
        i = self._read_string()      # string
        j = self._read_object()      # type 120
        k = self._read_string()      # string
        n = float(self._pop())       # STUDENT TIME for this assignment (Pic = Number = float)
        o = float(self._pop())       # Fordybelsestid summed over the subject (Pic = Number = float)
        p = self._read_object()      # type 10
        q = self._read_object()      # type 10
        r = self._pop()              # WEEK number
        s = self._read_object()      # type 112
        t = self._pop()              # int
        u = self._pop()              # int
        v = self._read_string()      # TITLE
        w = self._read_bool()        # boolean
        A = self._read_string()      # SUBJECT
        B = self._read_object()      # type 130
        C = self._read_object()      # START DATE (UDate)
        D = self._read_object()      # DEADLINE (UDate)
        F = self._read_bool()        # boolean

        return {
            '_class': 'OpgaveElev',
            'opgave_id': g,
            'teacher_file_container_id': t,  # b.t = OPGA container for teacher-attached files (bId in JS)
            'subject': v,
            'title': A,
            'student_time': n,
            'subject_total_hours': o,
            'week': r,
            'start_date': C,
            'deadline': f,
            'class_name': i,
            'description': k,
        }

    def _deserialize_aflevering_bedoemmelse(self) -> dict:
        """
        Deserialize AfleveringBedoemmelse (Ced function - line 28976).

        Field meanings verified against a graded assignment (Dec 2026):
        Fed(b, pop)           -> b.a = int    file container with the teacher's corrected files
        Ged(b, Fic(a), 43)    -> b.b = object (unknown, 0 when graded)
        Hed(b, Mic(a, pop))   -> b.c = string grade, e.g. "7"
        Ied(b, Mic(a, pop))   -> b.d = string written feedback
        Jed(b, pop)           -> b.e = int    aflevering id (same as Aflevering.j)
        Ked(b, Fic(a), 10)    -> b.f = UDate  when the teacher graded it
        Led(b, Fic(a), 112)   -> b.g = Medarbejder who graded it
        """
        a = self._pop()
        self._read_object()
        c = self._read_string()
        d = self._read_string()
        e = self._pop()
        f = self._read_object()
        g = self._read_object()

        return {
            '_class': 'AfleveringBedoemmelse',
            'file_container_id': a,
            'grade': c,
            'feedback': d,
            'aflevering_id': e,
            'graded_at': f if isinstance(f, datetime) else None,
            'graded_by': (g.get('name') or g.get('initialer')) if isinstance(g, dict) else None,
        }

    def _deserialize_bruger_base(self) -> dict:
        """
        Deserialize Bruger base class (d7c function in current opgave JS).

        Reads 26 fields total — verified against live opgave cache.js (s7c).
        Field 26 (b.tb) was added in a server-side update; missing it caused
        every downstream object to misalign and made parse_assignments
        return an empty list. Field 11 (an untyped object) was added in front
        of the name in Oct 2026, shifting every later field by one.
        """
        f1 = self._read_object()     # 1. tqb(kic, 500)
        f2 = self._read_object()     # 2. tqb(kic, 44) — UDate
        f3 = self._read_string()     # 3. ric(pop) — string
        f4 = self._read_object()     # 4. vqb(kic)
        f5 = self._read_string()     # 5. ric(pop)
        f6 = self._read_string()     # 6. ric(pop)
        f7 = self._read_object()     # 7. tqb(kic, 10)
        f8 = self._read_string()     # 8. ric(pop)
        f9 = self._read_string()     # 9. ric(pop) — initials
        f10 = self._read_object()    # 10. tqb(kic, 44)
        f11 = self._read_object()    # 11. vqb(kic) — added Oct 2026
        f12 = self._read_string()    # 12. ric(pop) — name
        f13 = self._read_string()    # 13. ric(pop)
        f14 = self._read_object()    # 14. vqb(kic)
        f15 = self._read_object()    # 15. tqb(kic, 22)
        f16 = self._read_object()    # 16. vqb(kic)
        f17 = self._read_object()    # 17. vqb(kic)
        f18 = self._read_object()    # 18. vqb(kic)
        f19 = self._read_object()    # 19. tqb(kic, 10)
        f20 = self._read_object()    # 20. tqb(kic, 200)
        f21 = self._read_object()    # 21. tqb(kic, 10)
        f22 = self._read_object()    # 22. tqb(kic, 10)
        f23 = self._read_string()    # 23. ric(pop)
        f24 = self._read_string()    # 24. ric(pop)
        f25 = self._read_string()    # 25. ric(pop)
        f26 = self._read_string()    # 26. ric(pop) — b.tb

        return {
            'name': f12 or '',
            'initials': f9 or '',
        }

    def _deserialize_bruger_medarbejder(self) -> dict:
        """
        Deserialize Medarbejder (c9c function - line 22738).

        f9c(b, Fic(a))        -> b.xx = object (wqb)
        g9c(b, pop)           -> b.yy = int
        h9c(b, pop)           -> b.zz = int
        i9c(b, Mic(a, pop))   -> b.aa = string
        U7c(a, b)             -> Bruger base class (15 fields)
        """
        f9c = self._read_object()    # object (wqb)
        g9c = self._pop()            # int
        h9c = self._pop()            # int
        i9c = self._read_string()    # string (initialer?)

        # Read Bruger base class fields
        base = self._deserialize_bruger_base()

        return {
            '_class': 'Medarbejder',
            'initialer': i9c or base.get('initials', ''),
            'name': base.get('name', ''),
        }

    def _deserialize_bruger_elev(self) -> dict:
        """
        Deserialize Elev (D9c function in current opgave JS).

        19 own fields + Bruger base (26 fields). Verified against live JS.
        Field 13 (a string) was missing in older versions and caused the
        stack pointer to drift, silently breaking all subsequent
        Afleveringer. Fields 5 and 6 (plain ints, K9c/L9c) were added in
        front of the first string in Dec 2026.
        """
        self._read_object()          # 1.  G9c: object (cast)
        self._read_object()          # 2.  H9c: object type 10
        self._read_bool()            # 3.  I9c: boolean
        self._read_object()          # 4.  J9c: object type 44
        self._pop()                  # 5.  K9c: int (added Dec 2026)
        self._pop()                  # 6.  L9c: int (added Dec 2026)
        self._read_string()          # 7.  M9c: string
        self._read_object()          # 8.  N9c: object type 44
        self._read_object()          # 9.  O9c: object (cast)
        self._read_bool()            # 10. P9c: boolean
        self._read_object()          # 11. Q9c: object type 10
        elevnr = self._read_string()  # 12. R9c: string (elevnr)
        self._read_object()          # 13. S9c: object type 44
        self._read_string()          # 14. T9c: string
        self._read_string()          # 15. U9c: string
        self._read_object()          # 16. V9c: object type 10
        self._read_bool()            # 17. W9c: boolean
        self._read_string()          # 18. X9c: string
        self._read_object()          # 19. Y9c: object type 44

        base = self._deserialize_bruger_base()

        return {
            '_class': 'Elev',
            'elevnr': elevnr,
            'name': base.get('name', ''),
        }

    def _deserialize_undervisningsforloeb_resume(self) -> dict:
        """
        Deserialize UndervisningsforloebResume (Szd function - line 19679).

        Vzd(b, Mic(a, pop))   -> b.xx = string
        Wzd(b, Fic(a), 43)    -> b.yy = object (UDate)
        Xzd(b, Fic(a), 43)    -> b.zz = object (UDate)
        """
        title = self._read_string()  # string
        start = self._read_object()  # type 43 (UDate)
        end = self._read_object()    # type 43 (UDate)

        return {
            '_class': 'UndervisningsforloebResume',
            'title': title,
            'start': start,
            'end': end,
        }

    def parse_assignments(self, only_open: bool = False, strict: bool = False) -> List[dict]:
        """
        Parse assignment (Aflevering) objects from GWT response.

        Parses from the root ArrayList and extracts OpgaveElev data.

        Args:
            only_open: If True, only return non-submitted assignments
            strict: If True, raise instead of returning a silently empty/partial result

        Returns list of assignment dictionaries with:
        - subject
        - title
        - student_time (the assignment's Fordybelsestid) / subject_budget_hours (sum for the subject)
        - week
        - deadline
        - class_name
        - submitted (bool)
        - submission_date (str or empty)
        """
        # Reset position to start of data (read from end)
        self.pos = len(self.data)
        self.objects = []

        # Parse root object (should be ArrayList of Aflevering)
        try:
            root = self._read_object()
        except Exception as e:
            if strict:
                raise
            return []

        if strict:
            self._raise_if_misaligned()
            if not isinstance(root, list):
                raise ValueError(f"Unexpected top-level assignments object: {root!r:.200}")

        if not isinstance(root, list):
            return []

        # Extract OpgaveElev from each Aflevering
        assignments = []
        for afl in root:
            if not isinstance(afl, dict):
                continue

            # Check submission status
            # submitted = True if submission_date exists
            submitted = afl.get('submitted', False)

            # Check status enum - AfleveringStatus (type 182):
            # 0 = AABEN (Open), 1 = LAAST (Locked), 2 = RETTET (Graded), 3 = AFVIST, 4 = AFVISTRETTET
            status = afl.get('status')
            status_ordinal = status.get('ordinal') if isinstance(status, dict) else None
            is_open_status = status_ordinal == 0 or status_ordinal is None  # AABEN or no status

            bedoemmelse = afl.get('bedoemmelse')
            if not isinstance(bedoemmelse, dict):
                bedoemmelse = {}
            has_evaluation = bedoemmelse.get('graded_at') is not None

            # Filter if only_open is requested
            # Assignment is "open" if: not submitted AND has open status AND not evaluated by teacher
            if only_open and (submitted or not is_open_status or has_evaluation):
                continue

            # Get OpgaveElev from Aflevering.j field
            opgave = afl.get('opgave_elev')
            if not isinstance(opgave, dict) or opgave.get('_class') != 'OpgaveElev':
                continue

            # Format deadline
            deadline_str = ''
            deadline = opgave.get('deadline')
            if isinstance(deadline, datetime):
                deadline_str = deadline.strftime('%d.%m.%Y %H:%M')
            elif isinstance(deadline, str):
                deadline_str = deadline

            graded_at = bedoemmelse.get('graded_at')

            # Format submission date
            submission_date_str = ''
            submission_date = afl.get('submission_date')
            if isinstance(submission_date, datetime):
                submission_date_str = submission_date.strftime('%d.%m.%Y %H:%M')

            # Skip if no meaningful data
            if not opgave.get('subject') and not opgave.get('title'):
                continue

            assignments.append({
                'container_id': afl.get('container_id'),  # ID for student's submitted files (Aflevering.d)
                'opgave_id': opgave.get('opgave_id'),  # OpgaveElev.g — shared across assignments for same subject
                'teacher_file_container_id': opgave.get('teacher_file_container_id'),  # OpgaveElev.t — per-assignment teacher file container
                'subject': html.unescape(opgave.get('subject') or ''),
                'title': html.unescape(opgave.get('title') or ''),
                'description': opgave.get('description', ''),
                'deadline': deadline_str,
                'subject_budget_hours': str(opgave.get('subject_total_hours', '')),
                'student_time': str(opgave.get('student_time', '')),
                'class': opgave.get('class_name', ''),
                'week': str(opgave.get('week', '')),
                'submitted': submitted,
                'submission_date': submission_date_str,
                'status': AFLEVERING_STATUS_NAMES.get(status_ordinal, ''),
                'grade': bedoemmelse.get('grade') or '',
                'feedback': bedoemmelse.get('feedback') or '',
                'graded_at': graded_at.strftime('%d.%m.%Y %H:%M') if graded_at else '',
                'graded_by': bedoemmelse.get('graded_by') or '',
                'feedback_file_container_id': bedoemmelse.get('file_container_id') if has_evaluation else None,
            })

        return assignments

    def unparsed_classes(self) -> List[str]:
        """Classes that had no deserializer or failed to deserialize — a sign of stack drift."""
        return sorted({
            obj['_class'] for obj in self.objects
            if isinstance(obj, dict) and (obj.get('_unknown') or obj.get('_error'))
        })

    def _raise_if_misaligned(self):
        unparsed = self.unparsed_classes()
        if unparsed:
            raise ValueError(f"Unparsed GWT classes (stack likely misaligned): {unparsed}")
        # The payload holds only the returned object, so a correct parse consumes all of it
        if self.pos != 0:
            raise ValueError(f"{self.pos} values left unread on the GWT stack (stack misaligned)")

    def parse_lessons_direct(self, strict: bool = False) -> List[SkemaLesson]:
        """
        Parse lessons using top-down deserialization of PersSkemaData.

        Notes are attached to their owning lesson via the lesson_id key in
        PersSkemaData.b.B (HashMap {lesson_id -> SkemaNote2}). This is the
        same linkage the server uses, so `has_files` is per-lesson accurate.

        strict=True raises instead of returning a silently empty/partial result.
        """
        self.pos = len(self.data)
        self.objects = []

        try:
            top = self._read_object()
        except Exception:
            if strict:
                raise
            return []

        if strict:
            self._raise_if_misaligned()
            if not isinstance(top, dict) or top.get('_class') != 'PersSkemaData':
                raise ValueError(f"Unexpected top-level schedule object: {top!r:.200}")

        if not isinstance(top, dict):
            return []

        all_lessons = top.get('lessons', [])
        notes_by_lesson = top.get('notes_by_lesson', {})
        lessons = [l for l in all_lessons if isinstance(l, SkemaLesson)]

        for lesson in lessons:
            note = notes_by_lesson.get(str(lesson.lesson_id))
            if not isinstance(note, dict):
                continue

            hw_text = note.get('homework_text') or ''
            hw_html = note.get('homework_html') or ''
            note_text = note.get('note_text') or ''
            note_html = note.get('note_html') or ''

            if hw_text or hw_html:
                lesson.has_homework = True
                lesson.homework = hw_text or hw_html[:200]
            if note_text or note_html:
                lesson.has_note = True
                if not lesson.note or lesson.note == lesson.subject:
                    lesson.note = note_text or note_html[:200]
            if note.get('has_files'):
                lesson.has_files = True
                lesson.file_container_id = note.get('container_id', 0)

        return lessons


def parse_schedule_response(response: str, strict: bool = False) -> List[SkemaLesson]:
    """Parse a StudiePlus schedule GWT response into a list of lessons."""
    parser = GWTDeserializer(response)
    return parser.parse_lessons_direct(strict=strict)
