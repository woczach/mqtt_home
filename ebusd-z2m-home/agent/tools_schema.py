"""OpenAI-format tool (function) definitions for the heating agent."""

TOOLS = [
    {
        'type': 'function',
        'function': {
            'name': 'get_status',
            'description': 'Odczytaj aktualny stan systemu: temperatury pokoi, parametry pieca, ciepła woda i nadpisania. Użyj, gdy użytkownik pyta o stan, temperatury lub co się dzieje.',
            'parameters': {'type': 'object', 'properties': {}, 'required': []},
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'get_config',
            'description': 'Odczytaj pełną bieżącą konfigurację (harmonogram, nastawy kontrolera, woda, nadpisanie manual, pokoje).',
            'parameters': {'type': 'object', 'properties': {}, 'required': []},
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'turn_boiler_off',
            'description': 'Wyłącz piec (blokada palnika) na podaną liczbę minut. minutes=0 oznacza "aż do odwołania". Użyj dla "wyłącz piec" lub "okno otwarte, nie grzej".',
            'parameters': {
                'type': 'object',
                'properties': {
                    'minutes': {'type': 'integer', 'description': 'Na ile minut wyłączyć. 0 = aż do odwołania (domyślnie 0).'},
                    'reason': {'type': 'string', 'description': 'Powód (np. "okno otwarte"). Opcjonalne.'},
                },
                'required': [],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'turn_boiler_on',
            'description': 'Włącz piec / wróć do pracy automatycznej (czyści nadpisanie manual).',
            'parameters': {'type': 'object', 'properties': {}, 'required': []},
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'boost_heating',
            'description': 'Wymuś intensywne grzanie (nadpisanie manual boost) przez `minutes` minut do temperatury zasilania co najmniej `settemp`. Użyj dla "dogrzej", "mocniej grzej".',
            'parameters': {
                'type': 'object',
                'properties': {
                    'minutes': {'type': 'integer', 'description': 'Czas trwania w minutach (domyślnie 30).'},
                    'settemp': {'type': 'number', 'description': 'Minimalna temperatura zasilania 40-75 °C. Opcjonalne (domyślnie bieżąca/55).'},
                    'reason': {'type': 'string', 'description': 'Powód. Opcjonalne.'},
                },
                'required': [],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'set_water_temp',
            'description': 'Podnieś temperaturę ciepłej wody użytkowej (CWU) do `temp` °C na `minutes` minut (nadpisanie wody). Użyj dla "cieplejsza woda", "podnieś temperaturę wody".',
            'parameters': {
                'type': 'object',
                'properties': {
                    'temp': {'type': 'number', 'description': 'Temperatura CWU 30-60 °C.'},
                    'minutes': {'type': 'integer', 'description': 'Czas trwania w minutach (domyślnie 60).'},
                },
                'required': ['temp'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'set_room_temperature',
            'description': 'Ustaw temperaturę zadaną pokoju w bieżącym okresie harmonogramu. temp=0 wyłącza pokój. Użyj dla "ustaw 21 stopni w salonie".',
            'parameters': {
                'type': 'object',
                'properties': {
                    'room': {'type': 'string', 'enum': ['Jozef', 'Kuchnia', 'Salon', 'Sypialnia'], 'description': 'Nazwa pokoju.'},
                    'temp': {'type': 'number', 'description': 'Temperatura zadana °C (0 = wyłącz, 15-28).'},
                    'period': {'type': 'string', 'enum': ['Morning', 'Day', 'Evening', 'Night'], 'description': 'Okres harmonogramu. Opcjonalne (domyślnie bieżący).'},
                },
                'required': ['room', 'temp'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'clear_overrides',
            'description': 'Wyczyść wszystkie nadpisania (manual + woda) i wróć do pracy automatycznej.',
            'parameters': {'type': 'object', 'properties': {}, 'required': []},
        },
    },
]
