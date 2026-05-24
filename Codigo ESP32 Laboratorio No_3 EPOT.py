import bluetooth  # Módulo para usar el Bluetooth Low Energy (BLE) del ESP32
import utime  # Funciones de tiempo de MicroPython: sleep, ticks, etc.
from machine import Pin  # Clase para controlar los pines GPIO del microcontrolador

# ── Pines ──────────────────────────────
CRUCE_CERO = Pin(2, Pin.IN, Pin.PULL_UP)  # Pin 2 como entrada con pull-up: detecta el cruce por cero de la red eléctrica
PULSO_1    = Pin(21, Pin.OUT)  # Pin 21 como salida: dispara el semiciclo positivo (canal 1)
PULSO_2    = Pin(22, Pin.OUT)  # Pin 22 como salida: dispara el semiciclo negativo (canal 2)

# ── Variables compartidas ───────────────
ANG_DISPARO      = 90  # Ángulo de disparo inicial (0°=plena potencia, 180°=sin potencia)
ultimo_cruce     = 0  # Guarda el timestamp del último cruce detectado en microsegundos
TIEMPO_MINIMO_US = 4000  # Filtro anti-rebote: ignora cruces que ocurran en menos de 4ms
_semiciclo       = 1  # Lleva la cuenta del semiciclo actual: 1→positivo, 2→negativo, alterna en cada cruce

# Flags que escribe la ISR y lee el loop principal
_pendiente          = False  # La ISR lo pone en True cuando hay un disparo listo para procesar
_semiciclo_positivo = True  # Indica si el disparo pendiente es para el canal positivo o el negativo
_t_espera_us        = 0  # Cuántos microsegundos hay que esperar antes de disparar el pulso
_t_cruce_us         = 0  # Momento exacto en que ocurrió el cruce por cero (referencia de tiempo)

# ── Interrupción cruce cero ─────────────
def disparo(pin):  # Esta función se ejecuta automáticamente cuando el pin 2 cambia de estado
    global ultimo_cruce, _pendiente, _semiciclo  # Necesitamos modificar estas variables globales desde dentro de la función
    global _semiciclo_positivo, _t_espera_us, _t_cruce_us  # También estas otras, todas compartidas con el loop principal
    ahora = utime.ticks_us()  # Captura el tiempo actual con precisión de microsegundos
    if utime.ticks_diff(ahora, ultimo_cruce) < TIEMPO_MINIMO_US:  # Si pasaron menos de 4ms desde el último cruce…
        return  # …lo ignoramos: es ruido o rebote, no un cruce real
    ultimo_cruce = ahora  # Cruce válido: actualizamos la referencia temporal
    ang = ANG_DISPARO  # Leemos el ángulo actual para usarlo en este semiciclo
    if ang >= 175:  # Si el ángulo es casi 180°, la potencia sería mínima o nula…
        return  # …mejor no disparar nada: evitamos pulsos inútiles al final del semiciclo
    t_us = int(ang * 8333 / 180) if ang > 0 else 0  # Convierte el ángulo a µs de espera (8333µs = medio ciclo de 60Hz)
    _semiciclo_positivo = (_semiciclo == 1)  # Si estamos en semiciclo 1, el disparo va al canal positivo (PULSO_1)
    _semiciclo          = 2 if _semiciclo == 1 else 1  # Alternamos para el siguiente cruce: 1→2 o 2→1
    _t_espera_us        = t_us  # Le dejamos al loop principal cuánto tiempo debe esperar
    _t_cruce_us         = ahora  # Y el instante exacto del cruce como punto de referencia
    _pendiente          = True  # Señal para el loop: "hay un disparo esperando, ocúpate de él"

CRUCE_CERO.irq(trigger=Pin.IRQ_FALLING | Pin.IRQ_RISING, handler=disparo)  # Registra disparo() como ISR: se activa en flanco de bajada y de subida

# ── BLE UART ────────────────────────────
ble = bluetooth.BLE()  # Crea el objeto BLE del ESP32
ble.active(True)  # Enciende el radio Bluetooth
UART_UUID = bluetooth.UUID("6E400001-B5B3-F393-E0A9-E50E24DCCA9E")  # UUID del servicio NUS (Nordic UART Service): protocolo estándar para UART sobre BLE
UART_TX   = (bluetooth.UUID("6E400003-B5B3-F393-E0A9-E50E24DCCA9E"), bluetooth.FLAG_NOTIFY)  # Característica TX: el ESP32 notifica datos al celular
UART_RX   = (bluetooth.UUID("6E400002-B5B3-F393-E0A9-E50E24DCCA9E"), bluetooth.FLAG_WRITE | bluetooth.FLAG_WRITE_NO_RESPONSE)  # Característica RX: el celular escribe datos al ESP32
((tx, rx),) = ble.gatts_register_services([(UART_UUID, (UART_TX, UART_RX))])  # Registra el servicio GATT y obtiene los handles de TX y RX
conn_handle = None  # Guardará el identificador de la conexión activa (None = sin conexión)

def ble_irq(event, data):  # Se llama automáticamente cuando ocurre algo en BLE
    global conn_handle, ANG_DISPARO  # Modificamos estas dos variables desde dentro del callback
    if event == 1:  # Evento 1 = se conectó un dispositivo
        conn_handle = data[0]  # Guardamos su handle para poder comunicarnos con él
    elif event == 2:  # Evento 2 = el dispositivo se desconectó
        conn_handle = None  # Ya no hay conexión activa
        anunciar()  # Volvemos a anunciarnos para que alguien pueda reconectarse
    elif event == 3:  # Evento 3 = llegaron datos escritos por el dispositivo conectado
        try:  # Protegemos contra datos malformados con un try/except
            buf   = ble.gatts_read(rx)  # Leemos los bytes recibidos en la característica RX
            valor = float(buf.decode().strip())  # Decodificamos a texto y convertimos a número flotante
            if 0 <= valor <= 180:  # Solo aceptamos valores en el rango válido de ángulos
                ANG_DISPARO = valor  # Actualizamos el ángulo de disparo con el nuevo valor recibido
        except:
            pass  # Si algo falla (texto raro, valor inválido), simplemente lo ignoramos

def anunciar():  # Pone al ESP32 a emitir su nombre para que otros dispositivos puedan encontrarlo
    nombre  = b"ESP32_lab2"  # Nombre del dispositivo que verá quien escanee BLE desde el celular
    payload = bytes([len(nombre) + 1, 0x09]) + nombre  # Construye el paquete de anuncio: longitud + tipo 0x09 (Complete Local Name) + nombre
    ble.gap_advertise(100000, adv_data=payload)  # Emite el anuncio cada 100ms (100000µs) con el payload construido

ble.irq(ble_irq)  # Registra ble_irq() como el manejador de todos los eventos BLE
anunciar()  # Arrancamos el anuncio desde el inicio para que el ESP32 sea visible de inmediato

# ── Loop principal ───────────────────────
while True:  # Bucle infinito: el programa nunca termina
    if _pendiente:  # ¿La ISR dejó un disparo pendiente para procesar?
        positivo = _semiciclo_positivo  # Copiamos en locales para evitar condiciones de carrera con la ISR
        t_espera = _t_espera_us
        t_ref    = _t_cruce_us
        _pendiente = False  # Marcamos como procesado antes de entrar al timing crítico
        ya_pasaron = utime.ticks_diff(utime.ticks_us(), t_ref)  # Cuántos µs transcurrieron desde el cruce hasta ahora (el loop tiene latencia)
        restante   = t_espera - ya_pasaron  # Tiempo que aún falta para llegar al ángulo deseado dentro del semiciclo
        if restante > 0:  # Si aún no llegamos al momento correcto…
            utime.sleep_us(restante)  # …esperamos exactamente los µs que faltan
        if utime.ticks_diff(utime.ticks_us(), t_ref) < 8200:  # Seguridad: el disparo debe caer dentro del semiciclo (8.33ms = un semiciclo a 60Hz)
            if positivo:  # ¿Es el semiciclo positivo?
                PULSO_1.on()  # Activa el pin del canal positivo
                utime.sleep_us(800)  # Mantiene el pulso 800µs, suficiente para disparar un TRIAC
                PULSO_1.off()  # Apaga el pulso
            else:  # Es el semiciclo negativo
                PULSO_2.on()  # Activa el canal negativo
                utime.sleep_us(800)  # Pulso de 800µs igualmente
                PULSO_2.off()  # Apaga el pulso y termina el ciclo de disparo